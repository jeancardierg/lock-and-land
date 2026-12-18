"""Update check: is there a newer Lock & Land on the public repo's GitHub Releases?

Phase 1 of the updater plan: check and tell you. Nothing is downloaded or installed here.

How a check works:
- Stable channel: one plain file download, releases/latest/download/release-manifest.json on the public repo.
  "latest" never points at a draft or a pre-release, and it is not a REST API call, so GitHub's 60-calls-an-hour
  limit for unauthenticated clients does not apply. The beta channel (built, switched off for now) lists the last
  10 releases through the REST API instead.
- The manifest must carry a valid Ed25519 signature (release-manifest.json.sig) from one of PUBLIC_KEYS, which are
  built into the app. A manifest that fails the check is thrown away: a stolen GitHub token alone can't announce a
  fake version. With no key built in, checks stay off.
- ETag / If-None-Match: a 304 means nothing changed and nothing is downloaded. 403/429 wait for Retry-After or
  x-ratelimit-reset. Offline is silent; the next slot tries again.
- Only https to GitHub's own hosts, redirects followed by hand and each hop checked. Nothing about you is sent
  except a User-Agent with the app version and OS (GitHub sees your IP address, like any download).
- Store (MSIX) installs are updated by the Microsoft Store: no checks at all. Running from source: tell only.

State lives in data/update_state.json. Settings live in config.yaml under updates: {channel, mode}.
"""
from __future__ import annotations

import base64
import json
import logging
import os
import platform
import random
import sys
import threading
import time
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import urljoin, urlparse

from packaging.version import InvalidVersion, Version

from . import __version__

log = logging.getLogger(__name__)

REPO = "jeancardierg/lock-and-land"
MANIFEST = "release-manifest.json"
SIGNATURE = MANIFEST + ".sig"
STABLE_URL = f"https://github.com/{REPO}/releases/latest/download/{MANIFEST}"
API_RELEASES = f"https://api.github.com/repos/{REPO}/releases?per_page=10"
RELEASE_PAGE = f"https://github.com/{REPO}/releases/tag/v{{version}}"
ALLOWED_HOSTS = {"github.com", "api.github.com", "objects.githubusercontent.com",
                 "release-assets.githubusercontent.com"}
MAX_MANIFEST_BYTES = 64 * 1024
TIMEOUT = 20

# Ed25519 public keys (base64 of the 32 raw bytes) that may sign release manifests. Generate the pair with
# `python packaging/update_signing.py keygen`: the private half goes into the release environment's
# UPDATE_SIGNING_KEY secret, the public half goes here. Keep the spare key's private half offline; a release
# signed with it can replace a leaked active key.
PUBLIC_KEYS: list[str] = [
    "ztTDzbB/iZhMP+zku/xH6Csf8gyn5RezO4TcWxX0cFk=",  # active: release environment secret UPDATE_SIGNING_KEY (3 Dec 2026)
    "Lq3fLR6Kehg+U4h05nhDDZDPTCJI+LezZMGKB5INf70=",  # spare: private half kept offline (3 Dec 2026)
]

CHANNELS = ("stable", "off")          # "beta" joins this when the beta channel is switched on
BETA_AVAILABLE = False
MODES = ("ask", "notify")             # ask before download and before install (default) / tell me only
DEFAULTS = {"channel": "stable", "mode": "ask"}
MIN_GAP = 6 * 3600                    # never check more often than this, unless you press Check now
EVERY = 24 * 3600                     # the background loop's interval (plus up to an hour of jitter)
STATE = "update_state.json"
PLATFORMS = ("windows-x64", "macos-arm64", "linux-x64")


class UpdateError(Exception):
    """A check that must not be trusted (bad signature, wrong host, malformed manifest)."""


# ---------------- versions and where we run ----------------

def parse(v: str | None) -> Version | None:
    """'v0.6.0', '0.6.0', 'v0.6.0-beta.1' -> Version; anything else -> None."""
    try:
        return Version(str(v or "").strip().lstrip("vV"))
    except InvalidVersion:
        return None


def current() -> str:
    return __version__


def build_commit() -> str:
    """The commit this build was made from (packaging/stamp_build.py), or "" when run from source (QA R3)."""
    try:
        from ._build import COMMIT
    except ImportError:
        return ""
    return COMMIT if isinstance(COMMIT, str) else ""


def platform_key() -> str | None:
    mach = platform.machine().lower()
    if sys.platform == "win32":
        return "windows-x64" if mach in ("amd64", "x86_64") else None
    if sys.platform == "darwin":
        return "macos-arm64" if mach == "arm64" else None
    if sys.platform.startswith("linux"):
        return "linux-x64" if mach in ("x86_64", "amd64") else None
    return None


def _store_package() -> bool:
    """True when this Windows build runs as a Store/MSIX package (it then has a package identity)."""
    if sys.platform != "win32":
        return False
    if "\\windowsapps\\" in sys.executable.lower():
        return True
    try:
        import ctypes
        length = ctypes.c_uint32(0)
        # APPMODEL_ERROR_NO_PACKAGE (15700) = a normal, unpackaged program
        rc = ctypes.windll.kernel32.GetCurrentPackageFullName(ctypes.byref(length), None)
        return rc != 15700
    except Exception:
        return False


def install_kind() -> str:
    """store: the Store updates it · source: python -m lock_and_land · appimage · installer (Inno / .dmg)."""
    if os.environ.get("LOCK_AND_LAND_INSTALL_KIND"):           # tests and special builds
        return os.environ["LOCK_AND_LAND_INSTALL_KIND"]
    if _store_package():
        return "store"
    if not getattr(sys, "frozen", False):
        return "source"
    if sys.platform.startswith("linux"):
        return "appimage" if os.environ.get("APPIMAGE") else "linux-other"
    return "installer"


# ---------------- settings ----------------

def settings(cfg: dict) -> dict:
    u = cfg.get("updates") if isinstance(cfg.get("updates"), dict) else {}
    ch = u.get("channel", DEFAULTS["channel"])
    if ch not in CHANNELS and not (ch == "beta" and BETA_AVAILABLE):
        ch = DEFAULTS["channel"]
    mode = u.get("mode", DEFAULTS["mode"])
    return {"channel": ch, "mode": mode if mode in MODES else DEFAULTS["mode"]}


def validate_settings(body: dict) -> dict:
    ch, mode = body.get("channel"), body.get("mode")
    allowed = CHANNELS + (("beta",) if BETA_AVAILABLE else ())
    if ch not in allowed:
        raise ValueError(f"Unknown update channel: {ch}")
    if mode not in MODES:
        raise ValueError(f"Unknown update mode: {mode}")
    return {"channel": ch, "mode": mode}


def enabled(cfg: dict) -> tuple[bool, str]:
    """(checks may run, why not). Store builds and builds without a signing key never check."""
    kind = install_kind()
    if kind == "store":
        return False, "store"
    if not PUBLIC_KEYS:
        return False, "no_key"
    if settings(cfg)["channel"] == "off":
        return False, "off"
    return True, ""


# ---------------- state file ----------------

def _state_path() -> Path:
    from .config import DATA
    return DATA / STATE


def load_state() -> dict:
    try:
        st = json.loads(_state_path().read_text(encoding="utf-8"))
        return st if isinstance(st, dict) else {}
    except (OSError, ValueError):
        return {}


# The check, Skip, the alert and the installer each read, change and save the state from their own thread: every
# such save goes through this lock, and the check (which waits on the network in between) saves only what it changed.
_lock = threading.RLock()


def save_state(st: dict) -> None:
    p = _state_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f"{p.name}.{os.getpid()}.{threading.get_ident()}.tmp")  # one temp file per writer
    with _lock:
        try:
            tmp.write_text(json.dumps(st, indent=1, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, p)
        finally:
            tmp.unlink(missing_ok=True)


def _save_changes(before: dict, after: dict) -> dict:
    """Save only the keys that went from `before` to `after`, on top of the state as it is now (a Skip pressed
    during a check stays). Returns the merged state."""
    with _lock:
        st = load_state()
        for k in before.keys() - after.keys():
            st.pop(k, None)
        for k, v in after.items():
            if k not in before or before[k] != v:
                st[k] = v
        save_state(st)
        return st


# ---------------- network ----------------

def _headers(extra: dict | None = None) -> dict:
    h = {"User-Agent": f"LockAndLand/{current()} ({platform.system()} {platform.machine()})",
         "Accept": "application/octet-stream, application/json"}
    h.update(extra or {})
    return h


def _check_url(url: str) -> None:
    u = urlparse(url)
    if u.scheme != "https" or (u.hostname or "").lower() not in ALLOWED_HOSTS:
        raise UpdateError(f"refused update host: {u.scheme}://{u.hostname}")


def _get(url: str, headers: dict | None = None, session=None):
    """GET with every redirect hop checked against ALLOWED_HOSTS. Returns the final response."""
    import requests
    s = session or requests
    for _ in range(6):
        _check_url(url)
        r = s.get(url, headers=_headers(headers), timeout=TIMEOUT, allow_redirects=False, stream=True)
        if r.status_code in (301, 302, 303, 307, 308) and r.headers.get("Location"):
            url = urljoin(url, r.headers["Location"])
            r.close()
            continue
        return r
    raise UpdateError("too many redirects")


def _body(r) -> bytes:
    data = b""
    for chunk in r.iter_content(8192):
        data += chunk
        if len(data) > MAX_MANIFEST_BYTES:
            r.close()
            raise UpdateError("manifest too large")
    return data


def _wait_until(r) -> float | None:
    """For 403/429: when we may ask again (epoch seconds), from Retry-After or x-ratelimit-reset."""
    ra = r.headers.get("Retry-After")
    if ra:
        try:
            return time.time() + max(60, int(ra))
        except ValueError:
            try:
                return parsedate_to_datetime(ra).timestamp()
            except (TypeError, ValueError):
                pass
    reset = r.headers.get("x-ratelimit-reset")
    if reset and reset.isdigit():
        return max(time.time() + 60, float(reset))
    return time.time() + 3600


class RateLimited(Exception):
    def __init__(self, until: float):
        super().__init__(f"rate limited until {until}")
        self.until = until


# ---------------- manifest ----------------

def verify(manifest: bytes, signature: bytes, keys: list[str] | None = None) -> dict:
    """Check the Ed25519 signature over the exact manifest bytes, then its shape. Raises UpdateError."""
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    keys = PUBLIC_KEYS if keys is None else keys
    if not keys:
        raise UpdateError("no update signing key is built into this app")
    try:
        sig = base64.b64decode(signature.strip(), validate=True)
    except ValueError as e:
        raise UpdateError("signature is not base64") from e
    for k in keys:
        try:
            Ed25519PublicKey.from_public_bytes(base64.b64decode(k)).verify(sig, manifest)
            break
        except (InvalidSignature, ValueError):
            continue
    else:
        raise UpdateError("manifest signature does not match")
    try:
        m = json.loads(manifest.decode("utf-8"))
    except ValueError as e:
        raise UpdateError("manifest is not JSON") from e
    return _shape(m)


def _valid_date(d) -> bool:
    import datetime
    try:
        return isinstance(d, str) and len(d) == 10 and datetime.date.fromisoformat(d).isoformat() == d
    except ValueError:
        return False


def _expired(m: dict) -> bool:
    """A signed manifest past its "expires" day (UTC) is old news: an attacker replaying it offers nothing."""
    import datetime
    return bool(m.get("expires")) and m["expires"] < datetime.datetime.now(datetime.timezone.utc).date().isoformat()


def _shape(m) -> dict:
    if not isinstance(m, dict) or parse(m.get("version")) is None:
        raise UpdateError("manifest has no valid version")
    files = m.get("files")
    if not isinstance(files, dict):
        raise UpdateError("manifest has no files")
    for k, f in files.items():
        if k not in PLATFORMS or not isinstance(f, dict):
            raise UpdateError(f"manifest file entry {k!r} is not valid")
        sha = str(f.get("sha256", ""))
        if len(sha) != 64 or any(c not in "0123456789abcdef" for c in sha):
            raise UpdateError(f"manifest file {k} has no valid sha256")
        if not isinstance(f.get("name"), str) or "/" in f["name"] or "\\" in f["name"]:
            raise UpdateError(f"manifest file {k} has no valid name")
        if not isinstance(f.get("size"), int) or f["size"] <= 0:
            raise UpdateError(f"manifest file {k} has no valid size")
    if m.get("min_supported") is not None and parse(m["min_supported"]) is None:
        raise UpdateError("manifest min_supported is not a version")
    if m.get("expires") is not None and not _valid_date(m["expires"]):
        raise UpdateError("manifest expires is not a YYYY-MM-DD date")
    notes = m.get("notes") if isinstance(m.get("notes"), dict) else {}
    m["notes"] = {k: str(v)[:4000] for k, v in notes.items() if k in ("en", "es") and v}
    m["tag"] = "v" + str(m["version"]).strip().lstrip("vV")  # the release tag the files sit under
    m["version"] = str(parse(m["version"]))
    return m


def _fetch_signed(url_manifest: str, url_sig: str, st: dict, session=None) -> dict | None:
    """Fetch + verify one manifest. Returns None on 304 (the cached manifest is still current)."""
    etag = st.get("etag") if st.get("etag_url") == url_manifest else None
    r = _get(url_manifest, {"If-None-Match": etag} if etag and st.get("manifest") else None, session)
    if r.status_code == 304:
        r.close()
        return None
    if r.status_code in (403, 429):
        r.close()
        raise RateLimited(_wait_until(r))
    if r.status_code == 404:
        r.close()
        raise UpdateError("no release manifest published yet")
    if r.status_code != 200:
        r.close()
        raise UpdateError(f"manifest download failed: HTTP {r.status_code}")
    data, new_etag = _body(r), r.headers.get("ETag")
    rs = _get(url_sig, None, session)
    if rs.status_code in (403, 429):
        rs.close()
        raise RateLimited(_wait_until(rs))
    if rs.status_code != 200:
        rs.close()
        raise UpdateError(f"signature download failed: HTTP {rs.status_code}")
    m = verify(data, _body(rs))
    st["etag"], st["etag_url"] = new_etag, url_manifest
    return m


def _beta_urls(session=None) -> tuple[str, str]:
    """Newest release, pre-releases included, that carries a manifest: its manifest and signature URLs."""
    r = _get(API_RELEASES, {"Accept": "application/vnd.github+json"}, session)
    if r.status_code in (403, 429):
        r.close()
        raise RateLimited(_wait_until(r))
    if r.status_code != 200:
        r.close()
        raise UpdateError(f"release list failed: HTTP {r.status_code}")
    best = None
    for rel in json.loads(_body_any(r)):
        if rel.get("draft"):
            continue
        assets = {a.get("name"): a.get("browser_download_url") for a in rel.get("assets") or []}
        v = parse(rel.get("tag_name"))
        if v and assets.get(MANIFEST) and assets.get(SIGNATURE) and (best is None or v > best[0]):
            best = (v, assets[MANIFEST], assets[SIGNATURE])
    if not best:
        raise UpdateError("no release manifest published yet")
    return best[1], best[2]


def _body_any(r, limit: int = 2 * 1024 * 1024) -> bytes:
    data = b""
    for chunk in r.iter_content(65536):
        data += chunk
        if len(data) > limit:
            r.close()
            raise UpdateError("response too large")
    return data


# ---------------- the check ----------------

def check(cfg: dict, force: bool = False, session=None, now: float | None = None) -> dict:
    """Run one check if it is due (or force=True) and return the state the page shows."""
    now = time.time() if now is None else now
    st = load_state()
    ok, why = enabled(cfg)
    if not ok:
        return view(cfg, st, why)
    if not force:
        if now < float(st.get("wait_until") or 0):
            return view(cfg, st)
        if now - float(st.get("last_check") or 0) < MIN_GAP:
            return view(cfg, st)
    channel = settings(cfg)["channel"]
    before = json.loads(json.dumps(st))  # a deep copy, to see afterwards what this check changed
    st["last_check"], st["error"] = now, ""
    try:
        if channel == "beta":
            url_m, url_s = _beta_urls(session)
        else:
            url_m, url_s = STABLE_URL, STABLE_URL + ".sig"
        m = _fetch_signed(url_m, url_s, st, session)
        if m is not None:
            st["manifest"] = m
        st["channel"] = channel
        st.pop("wait_until", None)
    except RateLimited as e:
        st["wait_until"], st["error"] = e.until, "rate_limited"
    except UpdateError as e:
        log.warning("update check: %s", e)
        st["error"] = str(e)
    except Exception as e:  # offline, DNS, proxy: quiet, try again next time
        log.info("update check offline: %s", type(e).__name__)
        st["error"] = "offline"
    return view(cfg, _save_changes(before, st))


def view(cfg: dict, st: dict | None = None, why: str | None = None) -> dict:
    """What Configuration > Updates shows. Release notes are plain text (the page escapes them)."""
    from .i18n import lang
    st = load_state() if st is None else st
    if why is None:
        why = enabled(cfg)[1]
    m = st.get("manifest") or {}
    cur, latest = parse(current()), parse(m.get("version"))
    available = bool(not why and latest and cur and latest > cur and str(latest) != st.get("skipped")
                     and not _expired(m))
    notes = m.get("notes") or {}
    pk = platform_key()
    return {"current": current(), "commit": build_commit(), "settings": settings(cfg), "disabled": why, "kind": install_kind(),
            "beta_available": BETA_AVAILABLE, "last_check": st.get("last_check"), "error": st.get("error") or "",
            "available": available, "latest": str(latest) if latest else "",
            "notes": notes.get(lang()) or notes.get("en") or "",
            "security": bool(available and parse(m.get("min_supported")) and cur < parse(m["min_supported"])),
            "has_build": bool(pk and pk in (m.get("files") or {})),
            "release_url": RELEASE_PAGE.format(version=latest) if latest else "",
            "skipped": st.get("skipped") or ""}


def skip(version: str) -> dict:
    v = parse(version)
    if v is None:
        raise ValueError("Not a version")
    with _lock:
        st = load_state()
        st["skipped"] = str(v)
        save_state(st)
    return st


def maybe_notify(cfg: dict, info: dict) -> bool:
    """Tell you once per new version, through the update_available alert (desktop on, Telegram off by default)."""
    if not info.get("available") or info.get("settings", {}).get("mode") not in MODES:
        return False
    st = load_state()
    if st.get("notified") == info["latest"]:
        return False
    from . import notify
    from .i18n import t
    title = t("Lock & Land {version} is available", version=info["latest"])
    body = t("A security fix: please update soon.") if info.get("security") else \
        t("Open Configuration > Updates to see what is new.")
    notify.send(cfg, title, body, path="/connections#updates", event="update_available")
    with _lock:
        st = load_state()
        st["notified"] = info["latest"]
        save_state(st)
    return True


def next_wait() -> float:
    return EVERY + random.uniform(0, 3600)
