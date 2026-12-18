"""Report a problem: the in-app form's back end (Configuration -> Report a problem, the tray menu, /report).

A report = what the user typed + optional device info + optional redacted logs + up to 3 screenshots. The user sees
the exact text (preview) before anything leaves the computer. Sending tries, in order:

1. "direct": an HTTPS POST to the Google Apps Script web app that runs in the feedback Gmail account (no password
   ships in the app; the script mails the report into that inbox). Off until `ENDPOINT` (or config.yaml
   `feedback.endpoint`) is set.
2. "email": the user's own connected mailbox (Gmail sign-in or app password), only when the user chose to share that
   address as the reply address, so nothing goes out under their name without them asking for it.
3. "mail_app": a zip with the report saved next to the user's Downloads and a pre-filled mailto: link to attach it.

A report that couldn't go out because the computer was offline waits in data/feedback/outbox and is retried when the
app starts or the form is opened. Nothing here ever reads job ads, letters, CVs or the tracker's company names.
"""
from __future__ import annotations

import base64
import getpass
import io
import json
import logging
import os
import platform
import re
import secrets as _secrets
import shutil
import socket
import sys
import threading
import time
import zipfile
from datetime import datetime, timezone
from email.message import EmailMessage
from pathlib import Path
from urllib.parse import quote

from .textcheck import is_email

log = logging.getLogger(__name__)

# The feedback inbox and its Apps Script web app. Set both once the feedback Gmail account exists; config.yaml
# `feedback: {address: ..., endpoint: ...}` overrides them (useful for testing a new script deployment).
ADDRESS = "lock.and.land@gmail.com"
ENDPOINT = "https://script.google.com/macros/s/AKfycbyPsW1MexwonQsKNxsiqxxsrTPtHfG_fT7QLAsdYsC5vAeKjMJHdjeCYvHVNSAY_KCB/exec"

KINDS = ("bug", "feature", "question")
MAX_IMAGES = 3
MAX_IMAGES_BYTES = 5 * 1024 * 1024
MAX_TEXT = 8000
LOG_LINES = 200
IMAGE_TYPES = {"image/png": b"\x89PNG\r\n\x1a\n", "image/jpeg": b"\xff\xd8\xff", "image/gif": b"GIF8",
               "image/webp": b"RIFF"}
EXT = {"image/png": "png", "image/jpeg": "jpg", "image/gif": "gif", "image/webp": "webp"}


class ReportError(ValueError):
    """Something in the form the user can fix (shown on the page)."""


def settings(cfg: dict | None = None) -> dict:
    fb = ((cfg or {}).get("feedback") or {}) if isinstance(cfg, dict) else {}
    address = str(fb.get("address") or ADDRESS).strip()
    endpoint = str(fb.get("endpoint") or ENDPOINT).strip()
    if endpoint and not re.match(r"^https://script\.google(usercontent)?\.com/", endpoint):
        log.warning("feedback endpoint ignored: only a Google Apps Script web app address is allowed")
        endpoint = ""
    return {"address": address, "endpoint": endpoint, "ready": bool(address or endpoint)}


# ---------------- redaction ----------------

_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_PHONE = re.compile(r"(?<![\w.])(?:\+\d[\d \-().]{7,}\d|\(?\d{3}\)?[ .-]?\d{3}[ .-]?\d{3,4})(?![\w.])")
_TOKEN = re.compile(r"\b(?=[A-Za-z0-9_\-]*\d)(?=[A-Za-z0-9_\-]*[A-Za-z])[A-Za-z0-9_\-]{32,}\b")
# "password: x", "refresh_token=x", '"client_secret": "x"' (JSON quotes the name and the value). A Gmail app
# password is four groups of four letters, so after such a name take all four groups.
_BEARER = re.compile(r"(?i)\b((?:[a-z]+_)?(?:bearer|token|key|password|passwd|secret|apikey|api_key))"
                     r"([\"']?\s*[=:]\s*[\"']?|\s+)((?:[a-z]{4} ){3}[a-z]{4}\b|[^\s,;\"']+)")
_BASIC = re.compile(r"(?i)(authorization[\"']?\s*[=:]\s*[\"']?basic\s+)[A-Za-z0-9+/]+=*")  # base64 user:password
_TELEGRAM = re.compile(r"\b\d{5,}:[A-Za-z0-9_-]{20,}")  # a Telegram bot token, 123456789:AAH...
_IPV4 = re.compile(r"\b(?!127\.0\.0\.1\b)(?:\d{1,3}\.){3}\d{1,3}\b")


def _private_words() -> list[str]:
    """This computer's user name, computer name and home folders, longest first."""
    words: list[str] = []
    try:
        words.append(getpass.getuser())
    except Exception:
        pass
    for n in (socket.gethostname(), platform.node(), os.environ.get("USERNAME"), os.environ.get("USER"),
              os.environ.get("COMPUTERNAME")):
        if n:
            words.append(n)
    return sorted({w for w in words if w and len(w) >= 3}, key=len, reverse=True)


def _home_paths() -> list[str]:
    paths = {str(Path.home())}
    for v in ("USERPROFILE", "HOME", "LOCALAPPDATA", "APPDATA"):
        if os.environ.get(v):
            paths.add(os.environ[v])
    try:
        from .config import HOME
        paths.add(str(HOME))
    except Exception:
        pass
    out = set()
    for p in paths:
        if len(p) > 3:
            out |= {p, p.replace("\\", "/"), p.replace("\\", "\\\\")}
    return sorted(out, key=len, reverse=True)


def scrub(text: str, ips: bool = True) -> str:
    """Make log text safe to send: secrets the app knows, home folders, user and computer names, email addresses,
    phone numbers, IP addresses and anything that looks like a key or token."""
    from . import secrets
    text = secrets.redact(str(text or ""))
    for p in _home_paths():
        text = re.sub(re.escape(p), "<HOME>", text, flags=re.I)
    for w in _private_words():
        text = re.sub(rf"(?i)(?<![A-Za-z0-9]){re.escape(w)}(?![A-Za-z0-9])", "<NAME>", text)
    text = _TELEGRAM.sub("[redacted]", text)
    text = _BASIC.sub(r"\1[redacted]", text)
    text = _BEARER.sub(lambda m: f"{m.group(1)}{m.group(2)}[redacted]", text)
    text = _EMAIL.sub("<EMAIL>", text)
    text = _TOKEN.sub("[redacted]", text)
    if ips:  # off for device info, where versions like 131.0.2903.70 look like addresses
        text = _IPV4.sub("<IP>", text)
    text = _PHONE.sub("<PHONE>", text)
    return text


# ---------------- what gets collected ----------------

def _webview_version() -> str:
    if sys.platform != "win32":
        return "WebKit (system)" if sys.platform == "darwin" else "WebKitGTK (system)"
    try:
        import winreg
        key = r"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
        for root in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
            try:
                with winreg.OpenKey(root, key) as k:
                    return f"WebView2 {winreg.QueryValueEx(k, 'pv')[0]}"
            except OSError:
                continue
    except Exception:
        pass
    return "WebView2 (unknown)"


def _os_name() -> str:
    if sys.platform == "win32":
        v = sys.getwindowsversion()
        name = "Windows 11" if v.build >= 22000 else "Windows 10" if v.major == 10 else f"Windows {v.major}"
        try:
            ed = platform.win32_edition() or ""
        except Exception:
            ed = ""
        return f"{name} {ed} build {v.build}".replace("  ", " ")
    if sys.platform == "darwin":
        return f"macOS {platform.mac_ver()[0]}"
    return f"{platform.system()} {platform.release()}"


def _pkg_version(name: str) -> str:
    try:
        from importlib.metadata import version
        return version(name)
    except Exception:
        return ""


def _app_setup(cfg: dict) -> dict:
    """Which features are on: names and switches only, never addresses, keys, jobs or companies."""
    out: dict = {}
    try:
        src = cfg.get("sources") or {}
        out["sources_on"] = sorted(k for k, v in src.items() if isinstance(v, dict) and v.get("enabled"))
        out["sources_off"] = sorted(k for k, v in src.items() if isinstance(v, dict) and not v.get("enabled"))
    except Exception:
        pass
    try:
        from . import gmail
        kind, user = gmail.backend()
        out["email"] = ("app password" if kind == "imap" else "Gmail sign-in") if user else "not connected"
    except Exception:
        out["email"] = "unknown"
    try:
        out["phone_alerts"] = bool(((cfg.get("notify") or {}).get("telegram") or {}).get("enabled"))
    except Exception:
        pass
    try:
        from .config import DATA
        from .legacy import db_file
        db = db_file(DATA)
        out["database_mb"] = round(db.stat().st_size / 1024 / 1024, 1) if db.exists() else 0
    except Exception:
        pass
    try:
        from .db import DB
        from .states import STATES
        d = DB.shared()
        out["jobs_per_state"] = {s: n for s in STATES if (n := d.count_in_state(s))}
    except Exception as e:
        out["jobs_per_state"] = f"unavailable ({type(e).__name__})"
    return out


def device_info(cfg: dict | None = None, page: dict | None = None) -> dict:
    """Technical facts about this install for troubleshooting. Every probe is best effort and never raises."""
    from . import __version__, hardware
    cfg = cfg or {}
    info: dict = {"app": {"version": __version__}, "os": {}, "hardware": {}, "runtime": {}, "local_ai": {},
                  "setup": {}}
    try:
        from .config import DATA, FROZEN, HOME
        from . import i18n
        info["app"].update(install="installer" if FROZEN else "source", language=i18n.lang())
        started = (DATA / "workers.heartbeat")
        info["app"]["workers_running"] = started.exists() and time.time() - started.stat().st_mtime < 30
        du = shutil.disk_usage(HOME)
        info["hardware"]["disk_free_gb"] = round(du.free / 1024 ** 3, 1)
    except Exception as e:
        log.debug("device_info app: %s", e)
    try:
        info["os"] = {"name": _os_name(), "arch": platform.machine(),
                      "time_zone": time.strftime("%Z") or "", "utc_offset": time.strftime("%z")}
    except Exception:
        pass
    try:
        hw = hardware.detect(quick=True)  # the user waits on the preview: never the 50 s worst case
        info["hardware"].update(cpu=hw.get("cpu", ""), cores=hw.get("cores", 0), ram_gb=hw.get("ram_gb", 0),
                                ram_free_gb=hw.get("ram_free_gb", 0),
                                gpus=[{"name": g.get("name", ""), "vram_gb": g.get("vram_gb", 0)}
                                      for g in hw.get("gpus") or []])
    except Exception:
        pass
    info["runtime"] = {"python": platform.python_version(), "webview": _webview_version(),
                       "pywebview": _pkg_version("pywebview"), "fastapi": _pkg_version("fastapi")}
    try:
        from .db import DB
        DB.shared()
        info["runtime"]["database_opens"] = True
    except Exception as e:
        info["runtime"]["database_opens"] = f"no ({type(e).__name__})"
    try:
        from . import llm
        host = llm.host(cfg)
        o = hardware.ollama_info(host)
        info["local_ai"] = {"where": "this computer" if o.get("local") else "another computer",
                            "installed": o.get("installed"), "running": o.get("running"),
                            "version": o.get("version", ""), "models": sorted(o.get("models") or {})}
    except Exception:
        pass
    info["setup"] = _app_setup(cfg)
    page = page or {}
    screen = {k: page[k] for k in ("screen", "window", "scale", "theme") if isinstance(page.get(k), (str, int, float))}
    if screen:
        info["display"] = {k: str(v)[:40] for k, v in screen.items()}
    return json.loads(scrub(json.dumps(info), ips=False))


def log_tail(lines: int = LOG_LINES) -> str:
    """The last lines of the app and window logs, redacted."""
    from .config import DATA
    parts = []
    for name in ("lock-and-land.log", "window.log"):
        p = DATA / name
        try:
            with p.open("rb") as f:
                f.seek(0, 2)
                size = f.tell()
                f.seek(max(0, size - 400_000))
                text = f.read().decode("utf-8", "replace")
        except OSError:
            continue
        tail = text.splitlines()[-(lines if name == "lock-and-land.log" else lines // 4):]
        parts.append(f"===== {name} (last {len(tail)} lines) =====\n" + "\n".join(tail))
    return scrub("\n\n".join(parts)) if parts else "(no log file yet)"


# ---------------- the report ----------------

def _image(item: dict, n: int) -> dict:
    ctype = str(item.get("type") or "").lower()
    if ctype not in IMAGE_TYPES:
        raise ReportError("Screenshots must be PNG, JPEG, GIF or WebP images.")
    try:
        raw = base64.b64decode(str(item.get("data") or ""), validate=True)
    except Exception:
        raise ReportError("A screenshot couldn't be read. Remove it and add it again.")
    if not raw.startswith(IMAGE_TYPES[ctype]) or (ctype == "image/webp" and raw[8:12] != b"WEBP"):
        raise ReportError("A screenshot isn't a real image file. Remove it and add it again.")
    # Saved again from the pixels alone, so no metadata (a phone photo's EXIF holds where it was taken) goes out.
    from PIL import Image, ImageOps
    try:
        with Image.open(io.BytesIO(raw)) as im:
            im = ImageOps.exif_transpose(im)  # keep it the right way up once the EXIF is gone
            im.info = {}
            out = io.BytesIO()
            if ctype == "image/jpeg":
                im.convert("RGB").save(out, "JPEG", quality=90)
            else:
                ctype = "image/png"
                im.save(out, "PNG")
    except Exception:
        raise ReportError("A screenshot isn't a real image file. Remove it and add it again.")
    raw = out.getvalue()
    return {"name": f"screenshot-{n}.{EXT[ctype]}", "type": ctype, "data": base64.b64encode(raw).decode(),
            "bytes": len(raw)}


def build(form: dict, cfg: dict | None = None) -> dict:
    """Check the form and assemble the report exactly as it will be sent."""
    kind = str(form.get("kind") or "bug")
    if kind not in KINDS:
        raise ReportError("Choose Bug, Feature idea or Question.")
    title = " ".join(str(form.get("title") or "").split())[:140]
    if not title:
        raise ReportError("Give the report a short title.")
    text = {k: str(form.get(k) or "").strip()[:MAX_TEXT] for k in ("what", "steps", "expected")}
    if not text["what"]:
        raise ReportError("Describe what happened or what you'd like.")
    reply = str(form.get("reply_to") or "").strip()
    if reply and not is_email(reply, forbid="<>\"',;"):
        raise ReportError("The reply email doesn't look right. Leave it empty if you don't want a reply.")
    images = form.get("images") or []
    if not isinstance(images, list) or len(images) > MAX_IMAGES:
        raise ReportError("Attach at most 3 screenshots.")
    imgs = [_image(i, n + 1) for n, i in enumerate(images) if isinstance(i, dict)]
    if sum(i["bytes"] for i in imgs) > MAX_IMAGES_BYTES:
        raise ReportError("The screenshots are over 5 MB together. Remove one or use a smaller image.")
    rid = str(form.get("id") or "")
    if not re.fullmatch(r"[A-Z0-9]{6}", rid):
        rid = "".join(_secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(6))
    from . import __version__
    report = {"id": rid, "kind": kind, "title": title, **text, "reply_to": reply, "app_version": __version__,
              "created": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"), "images": imgs,
              "install_id": _install_id() if form.get("include_install_id") else "",
              "device": device_info(cfg, form.get("page") if isinstance(form.get("page"), dict) else None)
              if form.get("include_device", True) else None,
              "logs": log_tail() if form.get("include_logs", kind == "bug") else ""}
    return report


def subject(report: dict) -> str:
    label = {"bug": "Bug", "feature": "Feature", "question": "Question"}[report["kind"]]
    return f"[{label}] Lock & Land {report['app_version']} - {report['title']} ({report['id']})"


def as_text(report: dict) -> str:
    """The email body, and what the preview shows."""
    out = [subject(report), "",
           "What happened:" if report["kind"] == "bug" else "What you'd like:", report["what"] or "-", ""]
    if report["steps"]:
        out += ["Steps to repeat it:", report["steps"], ""]
    if report["expected"]:
        out += ["What you expected:", report["expected"], ""]
    out += [f"Reply to: {report['reply_to'] or '(no reply wanted)'}", f"Report id: {report['id']}",
            f"Sent: {report['created']}"]
    if report.get("install_id"):
        out.append(f"Install id: {report['install_id']}")
    if report["images"]:
        out.append("Screenshots: " + ", ".join(f"{i['name']} ({i['bytes'] // 1024} KB)" for i in report["images"]))
    if report.get("device"):
        out += ["", "--- Device ---", json.dumps(report["device"], indent=2, ensure_ascii=False)]
    if report.get("logs"):
        out += ["", "--- Logs (redacted; also attached as logs.txt) ---", f"{len(report['logs'].splitlines())} lines"]
    return "\n".join(out)


def preview(report: dict) -> dict:
    return {"id": report["id"], "subject": subject(report), "text": as_text(report), "logs": report.get("logs", ""),
            "images": [{"name": i["name"], "kb": i["bytes"] // 1024} for i in report["images"]]}


def _install_id() -> str:
    """A random id for this install (not tied to the user or the computer), so several reports from one device can
    be linked. Kept in data/feedback/install_id; delete the file to get a new one."""
    from .config import DATA
    p = DATA / "feedback" / "install_id"
    try:
        v = p.read_text(encoding="utf-8").strip()
        if re.fullmatch(r"[a-f0-9]{12}", v):
            return v
    except OSError:
        pass
    v = _secrets.token_hex(6)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(v, encoding="utf-8")
    return v


# ---------------- sending ----------------

TOTAL_SEND_S = 75  # a whole send, start to finish (requests' timeout only limits each read)


def send_direct(report: dict, endpoint: str, timeout: float = 30) -> str:
    """POST to the Apps Script web app. Raises ConnectionError when offline, RuntimeError when refused.
    A server that answers a byte at a time (a captive portal) is cut off after TOTAL_SEND_S: before, "Sending…"
    could stay up for good."""
    import requests
    payload = {"v": 1, "id": report["id"], "install": report.get("install_id") or report["id"],
               "subject": subject(report), "body": as_text(report), "reply_to": report["reply_to"],
               "logs": report.get("logs", ""), "website": "",  # website = honeypot: bots fill it, the script drops it
               "images": [{"name": i["name"], "type": i["type"], "data": i["data"]} for i in report["images"]]}
    out: dict = {}

    def post():
        try:
            out["r"] = requests.post(endpoint, data=json.dumps(payload),
                                     headers={"Content-Type": "text/plain;charset=utf-8"}, timeout=timeout)
        except Exception as e:  # noqa: BLE001  (handed back below)
            out["e"] = e
    t = threading.Thread(target=post, name="feedback-send", daemon=True)
    t.start()
    t.join(TOTAL_SEND_S)
    if t.is_alive():
        raise ConnectionError("Timeout")
    if isinstance(out.get("e"), requests.RequestException):
        raise ConnectionError(type(out["e"]).__name__) from out["e"]
    if "e" in out:
        raise out["e"]
    r = out["r"]
    try:
        ans = r.json()
    except ValueError:
        ans = {}
    if r.status_code != 200 or not ans.get("ok"):
        raise RuntimeError(str(ans.get("error") or f"HTTP {r.status_code}")[:200])
    return "direct"


def message(report: dict, to: str, sender: str) -> EmailMessage:
    m = EmailMessage()
    m["To"], m["From"], m["Subject"] = to, sender, subject(report)
    if report["reply_to"]:
        m["Reply-To"] = report["reply_to"]
    m.set_content(as_text(report))
    if report.get("logs"):
        m.add_attachment(report["logs"].encode("utf-8"), maintype="text", subtype="plain", filename="logs.txt")
    for i in report["images"]:
        main, sub = i["type"].split("/", 1)
        m.add_attachment(base64.b64decode(i["data"]), maintype=main, subtype=sub, filename=i["name"])
    return m


def send_own_email(report: dict, to: str) -> str:
    """From the user's own connected mailbox. Only when the reply address the user typed is that mailbox."""
    from . import gmail
    kind, user = gmail.backend()
    if not user or user.lower() != (report["reply_to"] or "").lower():
        raise RuntimeError("not allowed: the reply address isn't the connected mailbox")
    m = message(report, to, user)
    from .shutdown import sending
    with sending():
        if kind == "imap":
            from email.utils import make_msgid
            from . import mailimap
            m["Message-ID"] = make_msgid(domain=user.split("@")[-1])
            mailimap.send(user, m)
        else:
            raw = base64.urlsafe_b64encode(m.as_bytes()).decode()
            gmail.service().users().messages().send(userId="me", body={"raw": raw}).execute()
    return "email"


def downloads_dir() -> Path:
    d = Path.home() / "Downloads"
    return d if d.is_dir() else Path.home()


def save_for_mail_app(report: dict, address: str, folder: Path | None = None) -> dict:
    """Zip the report (text, logs, screenshots) and build a mailto: link that asks the user to attach it."""
    folder = folder or downloads_dir()
    path = folder / f"LockAndLand-report-{report['id']}.zip"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("report.txt", as_text(report))
        if report.get("logs"):
            z.writestr("logs.txt", report["logs"])
        for i in report["images"]:
            z.writestr(i["name"], base64.b64decode(i["data"]))
    path.write_bytes(buf.getvalue())
    body = (f"Please attach the file {path.name} from your {folder.name} folder before sending.\n\n"
            f"{report['what'][:1200]}\n\nReport id: {report['id']}\nApp: {report['app_version']}")
    url = f"mailto:{address}?subject={quote(subject(report))}&body={quote(body)}" if address else ""
    return {"route": "mail_app", "file": str(path), "file_name": path.name, "mailto": url}


def _outbox() -> Path:
    from .config import DATA
    d = DATA / "feedback" / "outbox"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _write(path: Path, report: dict) -> None:
    """Write a waiting report all at once: a half-written file (app closed mid-write) would never send."""
    tmp = path.with_name(path.name + f".{os.getpid()}.{threading.get_ident()}.tmp")  # not *.json: never picked up
    try:
        tmp.write_text(json.dumps(report), encoding="utf-8")
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def queue(report: dict) -> None:
    _write(_outbox() / f"{report['id']}.json", report)


OUTBOX_TRIES = 5  # server errors (HTTP 5xx) a waiting report gets before it is set aside
BUSY = "rate limited"  # the script's "too many reports right now, try later" answer: keep the report and retry


def _set_aside(p: Path, why: str) -> None:
    """Move a report that can't be sent to outbox/failed, so it isn't tried again on every start (kept, not
    deleted: the user may still want it)."""
    log.warning("feedback outbox %s set aside: %s", p.stem, scrub(why))
    failed = p.parent / "failed"
    try:
        failed.mkdir(exist_ok=True)
        os.replace(p, failed / p.name)
    except OSError:
        p.unlink(missing_ok=True)


def waiting() -> int:
    try:
        return len(list(_outbox().glob("*.json")))
    except OSError:
        return 0


def discard(report_id: str) -> None:
    if re.fullmatch(r"[A-Z0-9]{6}", str(report_id or "")):
        (_outbox() / f"{report_id}.json").unlink(missing_ok=True)


_retry_lock = threading.Lock()


def retry_outbox(cfg: dict | None = None) -> int:
    """Send what waits in the outbox through the direct route. Returns how many went out.
    One run at a time: the page (each time it opens) and the tray both call this, and parallel runs sent each
    waiting report several times."""
    if not _retry_lock.acquire(blocking=False):
        return 0
    try:
        return _retry_outbox(cfg)
    finally:
        _retry_lock.release()


def _retry_outbox(cfg: dict | None) -> int:
    s = settings(cfg)
    if not s["endpoint"]:
        return 0
    sent = 0
    for p in sorted(_outbox().glob("*.json")):
        try:
            report = json.loads(p.read_text(encoding="utf-8"))
            if not isinstance(report, dict):
                raise ValueError("not a report")
        except (OSError, ValueError) as e:  # cut short or damaged: it can never be sent
            _set_aside(p, f"unreadable ({type(e).__name__})")
            continue
        try:
            send_direct(report, s["endpoint"])
        except ConnectionError:
            break  # still offline: try again later
        except Exception as e:
            if str(e) == BUSY:
                break  # over the service's limits right now: keep it and try again later
            if re.fullmatch(r"HTTP 5\d\d", str(e)):  # the server had a problem: try again next time, a few times
                report["tries"] = int(report.get("tries") or 0) + 1
                if report["tries"] < OUTBOX_TRIES:
                    log.warning("feedback outbox %s: %s (try %d)", p.stem, scrub(str(e)), report["tries"])
                    try:
                        _write(p, report)
                    except OSError:
                        pass
                    continue
            _set_aside(p, str(e))  # refused (too large, bad data) or out of tries: sending again won't help
            continue
        p.unlink(missing_ok=True)
        sent += 1
    if sent:
        log.info("feedback: sent %d waiting report(s)", sent)
    return sent


def send(report: dict, cfg: dict | None = None) -> dict:
    """Try direct, then the user's own mailbox (only if they chose it), else queue it and offer the mail app."""
    s = settings(cfg)
    errors = []
    offline = busy = False
    if s["endpoint"]:
        try:
            send_direct(report, s["endpoint"])
            discard(report["id"])
            return {"route": "direct", "id": report["id"]}
        except ConnectionError as e:
            offline = True
            errors.append(f"direct: offline ({e})")
        except Exception as e:
            busy = str(e) == BUSY
            errors.append(f"direct: {e}")
    if s["address"] and report["reply_to"]:
        try:
            send_own_email(report, s["address"])
            discard(report["id"])
            return {"route": "email", "id": report["id"]}
        except Exception as e:
            errors.append(f"email: {type(e).__name__}")
    if offline or busy:
        queue(report)
    log.info("feedback %s not sent directly: %s", report["id"], scrub("; ".join(errors)) or "no route set up")
    return {"route": "none", "id": report["id"], "queued": offline or busy, "busy": busy,
            "can_mail_app": bool(s["address"])}
