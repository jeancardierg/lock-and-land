"""Update install, phase 2 (Windows, macOS, Linux AppImage): download after you say yes, verify, install after a second yes, roll back.

1. Download (first yes): the installer named in the signed manifest, from that release's GitHub download URL, GitHub
   hosts only. It stops as soon as it gets bigger than the manifest's size, and is kept only if its SHA256 matches.
   It lands in data/updates/ (never Temp). Best effort, the installer of the version you have now is fetched too
   (from its own signed manifest), so a failed update can be undone.
2. Install (second yes, or "when I quit"): the file is hashed again, the database is checked and backed up
   (backup.daily(force=True)), data/updates/pending.json records what is happening, then the normal quit runs
   (stop work, let an email send finish, Stopping countdown) and, as the app exits, the installer starts:
   /VERYSILENT /SUPPRESSMSGBOXES /NORESTART /CLOSEAPPLICATIONS /RELAUNCH=1. The installer starts the new version.
   macOS swaps the .app in place, Linux the AppImage file (the old one is kept next to it as a hidden .previous).
3. Health check: the new version counts its starts in pending.json. Up and working for HEALTHY_AFTER seconds
   (window channel open, workers running, database opens) = success. A normal quit before then (a restart for a
   setting) does not count (clean_exit). Two starts that crashed or were killed first = the third start rolls back:
   the kept installer of the old version runs silently and, if the new version changed the database schema, the
   pre-update backup is restored on the old version's first start. The bad version is skipped.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import plistlib
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from . import updater
from . import legacy
from .legacy import db_file

log = logging.getLogger(__name__)

HEALTHY_AFTER = 60          # seconds the new version must stay up
MAX_STARTS = 2              # failed starts before the next start rolls back
STALE_PENDING = 15 * 60     # an install that never started the new version: reported as failed after this
PROGRESS: dict = {}         # {"version", "done", "total", "state"} for the page while a download runs
_lock = threading.Lock()


class InstallError(Exception):
    pass


def is_windows() -> bool:
    return sys.platform == "win32"


def supported() -> bool:
    """Installs from the app: Windows (per-user Inno installer), macOS (the .app swapped in place, when this
    account may write where the app lives) and the Linux AppImage (the file swapped in place, same condition).
    Elsewhere the card links to the release page."""
    if updater.install_kind() == "appimage":
        return linux_note() == "" and linux_app() is not None
    if updater.install_kind() != "installer":
        return False
    if is_windows():
        return True
    return mac_note() == "" and mac_app() is not None


# ---------------- macOS: the app bundle is swapped in place ----------------

def mac_app() -> Path | None:
    """The running "Lock & Land.app" (LOCK_AND_LAND_MAC_APP overrides, for tests)."""
    if os.environ.get("LOCK_AND_LAND_MAC_APP"):
        return Path(os.environ["LOCK_AND_LAND_MAC_APP"])
    if sys.platform != "darwin" or not getattr(sys, "frozen", False):
        return None
    for a in Path(sys.executable).resolve().parents:
        if a.suffix == ".app":
            return a
    return None


def mac_note() -> str:
    """'' when the app can replace itself; 'mac_perm' when this account can't write where the app lives
    (a standard account and /Applications): then the card offers the download page instead of asking for a password."""
    app = mac_app()
    if app is None:
        return ""
    return "" if os.access(app.parent, os.W_OK) and os.access(app, os.W_OK) else "mac_perm"


def _run(cmd: list[str], timeout: int = 300) -> None:
    subprocess.run(cmd, check=True, capture_output=True, timeout=timeout)


def _quiet(cmd: list[str]) -> None:
    """A clean-up step whose failure changes nothing (detach, quarantine flag)."""
    try:
        subprocess.run(cmd, capture_output=True, timeout=120)
    except (OSError, subprocess.SubprocessError) as e:
        log.info("%s: %s", cmd[0], e)


# Waits for the app (pid $1) to exit, moves $2 (the app) to $4, moves $3 into its place and opens it with $5.
# If the second move fails the old app goes back. Used for the update ($3 = staged new app, $4 = .previous) and
# for the rollback ($3 = .previous, $4 = .failed).
SWAP = r"""pid="$1"; app="$2"; new="$3"; old="$4"; opener="${5:-open}"
i=0; while kill -0 "$pid" 2>/dev/null && [ "$i" -lt 240 ]; do sleep 0.5; i=$((i+1)); done
rm -rf "$old"
mv "$app" "$old" || exit 1
if ! mv "$new" "$app"; then mv "$old" "$app"; "$opener" "$app"; exit 1; fi
"$opener" "$app"
"""


def mac_swap_cmd(app: str, new: str, old: str, opener: str = "open") -> list[str]:
    return ["/bin/sh", "-c", SWAP, "lock-and-land-update", str(os.getpid()), app, new, old, opener]


def mac_stage(dmg: Path, version: str) -> dict:
    """Copy the new app out of the verified .dmg next to the installed one (same volume, so the swap is a rename),
    check it is that version and its signature holds, and clear the quarantine flag on the copy."""
    app = mac_app()
    if app is None:
        raise InstallError("can't find the installed app")
    if mac_note():
        raise InstallError("this account can't replace the app where it is: use the download page")
    staged, previous = app.parent / f".{app.name}.new", app.parent / f".{app.name}.previous"
    shutil.rmtree(staged, ignore_errors=True)
    mnt = Path(tempfile.mkdtemp(prefix="lock-and-land-dmg-"))
    try:
        _run(["hdiutil", "attach", "-nobrowse", "-readonly", "-noautoopen", "-mountpoint", str(mnt), str(dmg)])
        try:
            apps = [p for p in mnt.iterdir() if p.suffix == ".app" and not p.is_symlink()]
            if len(apps) != 1:
                raise InstallError("the disk image does not hold one app")
            _run(["ditto", str(apps[0]), str(staged)])
        finally:
            _quiet(["hdiutil", "detach", "-force", str(mnt)])
        info = plistlib.loads((staged / "Contents" / "Info.plist").read_bytes())
        if str(updater.parse(info.get("CFBundleShortVersionString"))) != version:
            raise InstallError(f"the app in the disk image is not version {version}")
        _run(["codesign", "--verify", "--deep", "--strict", str(staged)])
    except subprocess.CalledProcessError as e:
        shutil.rmtree(staged, ignore_errors=True)
        raise InstallError(f"{Path(e.cmd[0]).name} failed on the new app") from e
    except Exception:
        shutil.rmtree(staged, ignore_errors=True)
        raise
    finally:
        shutil.rmtree(mnt, ignore_errors=True)
    _quiet(["xattr", "-dr", "com.apple.quarantine", str(staged)])  # after the checks, never before
    return {"app": str(app), "staged": str(staged), "previous": str(previous)}


# ---------------- Linux: the AppImage file is swapped in place ----------------

def linux_app() -> Path | None:
    """The AppImage file this app runs from ($APPIMAGE; LOCK_AND_LAND_APPIMAGE overrides, for tests)."""
    from .hostenv import appimage
    a = appimage()
    return a if a is not None and a.is_file() and not a.is_symlink() else None


def linux_note() -> str:
    """'' when the AppImage can replace itself; 'linux_perm' when this account can't write the file or its folder
    (an AppImage someone put in /opt or /usr/local/bin): then the card offers the download page."""
    app = linux_app()
    if app is None:
        return ""
    return "" if os.access(app.parent, os.W_OK) and os.access(app, os.W_OK) else "linux_perm"


def is_appimage(path: Path) -> bool:
    """An ELF file with the AppImage type 2 mark ("AI" 2 at byte 8)."""
    try:
        with path.open("rb") as f:
            head = f.read(11)
    except OSError:
        return False
    return head[:4] == b"\x7fELF" and head[8:11] == b"AI\x02"


# Waits for the app (pid $1) to exit, moves the AppImage $2 to $4, moves $3 into its place and starts it, detached.
# If the second move fails the old one goes back. Update: $3 = staged new file, $4 = .previous; rollback: $3 =
# .previous, $4 = .failed. Same folder, so each move is a rename: the file is never half written.
LINUX_SWAP = r"""pid="$1"; app="$2"; new="$3"; old="$4"
start() { "$1" </dev/null >/dev/null 2>&1 & }
i=0; while kill -0 "$pid" 2>/dev/null && [ "$i" -lt 240 ]; do sleep 0.5; i=$((i+1)); done
rm -f "$old"
mv "$app" "$old" || exit 1
if ! mv "$new" "$app"; then mv "$old" "$app"; start "$app"; exit 1; fi
start "$app"
"""


def linux_swap_cmd(app: str, new: str, old: str) -> list[str]:
    return ["/bin/sh", "-c", LINUX_SWAP, "lock-and-land-update", str(os.getpid()), app, new, old]


def linux_stage(img: Path, version: str, digest: str) -> dict:
    """Copy the verified AppImage next to the running one (same folder, so the swap is a rename), check the copy is
    byte for byte the signed release and an AppImage, and make it executable."""
    app = linux_app()
    if app is None:
        raise InstallError("can't find the AppImage this app runs from")
    if linux_note():
        raise InstallError("this account can't replace the AppImage where it is: use the download page")
    staged, previous = app.parent / f".{app.name}.new", app.parent / f".{app.name}.previous"
    try:
        staged.unlink(missing_ok=True)
        shutil.copyfile(img, staged)
        if sha256(staged) != digest:
            raise InstallError(f"the copy of version {version} does not match the signed release")
        if not is_appimage(staged):
            raise InstallError("the download is not an AppImage")
        staged.chmod(0o755)
    except Exception:
        staged.unlink(missing_ok=True)
        raise
    return {"app": str(app), "staged": str(staged), "previous": str(previous)}


def _remove(path: str | None) -> None:
    """Delete a leftover: a folder (macOS .app) or a file (Linux AppImage)."""
    if not path:
        return
    p = Path(path)
    if p.is_dir() and not p.is_symlink():
        shutil.rmtree(p, ignore_errors=True)
    else:
        p.unlink(missing_ok=True)


def updates_dir() -> Path:
    from .config import DATA
    d = DATA / "updates"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _pending_path() -> Path:
    return updates_dir() / "pending.json"


def load_pending() -> dict | None:
    try:
        p = json.loads(_pending_path().read_text(encoding="utf-8"))
        return p if isinstance(p, dict) else None
    except (OSError, ValueError):
        return None


def _save_pending(p: dict | None) -> None:
    if p is None:
        _pending_path().unlink(missing_ok=True)
        return
    tmp = _pending_path().with_suffix(".tmp")
    tmp.write_text(json.dumps(p, indent=1), encoding="utf-8")
    os.replace(tmp, _pending_path())


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def asset_url(m: dict, name: str) -> str:
    return f"https://github.com/{updater.REPO}/releases/download/{m['tag']}/{name}"


# ---------------- download ----------------

def _fetch_file(url: str, dest: Path, size: int, digest: str, session=None, progress: dict | None = None) -> Path:
    """Stream url to dest.part, refusing more than size bytes; keep it only if size and SHA256 match."""
    if dest.exists() and dest.stat().st_size == size and sha256(dest) == digest:
        return dest
    part = dest.with_name(dest.name + ".part")
    r = updater._get(url, None, session)
    try:
        if r.status_code != 200:
            raise InstallError(f"download failed: HTTP {r.status_code}")
        h, n = hashlib.sha256(), 0
        with part.open("wb") as f:
            for chunk in r.iter_content(1 << 16):
                n += len(chunk)
                if n > size:
                    raise InstallError("download is bigger than the release says")
                h.update(chunk)
                f.write(chunk)
                if progress is not None:
                    progress["done"] = n
    except Exception:
        part.unlink(missing_ok=True)
        raise
    finally:
        r.close()
    if n != size or h.hexdigest() != digest:
        part.unlink(missing_ok=True)
        raise InstallError("download does not match the signed release (size or SHA256)")
    os.replace(part, dest)
    return dest


def _signed_manifest(version: str, session=None) -> dict:
    """That version's own signed manifest, from its release on GitHub."""
    base = f"https://github.com/{updater.REPO}/releases/download/v{version}/"
    rm = updater._get(base + updater.MANIFEST, None, session)
    rs = updater._get(base + updater.SIGNATURE, None, session)
    if rm.status_code != 200 or rs.status_code != 200:
        raise InstallError(f"version {version} has no signed manifest")
    m = updater.verify(updater._body(rm), updater._body(rs))
    if m["version"] != str(updater.parse(version)):
        raise InstallError("manifest is for another version")
    return m


def _keep_current_installer(session=None) -> None:
    """Best effort: the installer of the version you have now, verified by its own signed manifest (rollback)."""
    if not is_windows():
        return  # macOS keeps the previous app itself for a rollback
    st = updater.load_state()
    have = st.get("rollback_installer")
    if have and have.get("version") == updater.current() and Path(have.get("path", "")).exists():
        return
    try:
        m = _signed_manifest(updater.current(), session)
        f = m["files"].get(updater.platform_key() or "")
        if not f:
            raise InstallError("no installer for this computer")
        path = _fetch_file(asset_url(m, f["name"]), updates_dir() / f["name"], f["size"], f["sha256"], session)
        st = updater.load_state()
        st["rollback_installer"] = {"version": m["version"], "path": str(path), "sha256": f["sha256"]}
        updater.save_state(st)
    except Exception as e:  # rollback then falls back to the release page
        log.info("no rollback installer for %s: %s", updater.current(), e)


def download(cfg: dict, session=None) -> dict:
    """Download the offered version (the first yes). Blocking: start_download() runs it in the background."""
    info = updater.view(cfg)
    if not info.get("available"):
        raise InstallError("no update to download")
    if not supported():
        raise InstallError("installing from the app works on Windows for now: use the download page")
    st = updater.load_state()
    m = st["manifest"]
    f = (m.get("files") or {}).get(updater.platform_key() or "")
    if not f:
        raise InstallError("this release has no installer for this computer")
    if not _lock.acquire(blocking=False):
        raise InstallError("a download is already running")
    try:
        PROGRESS.clear()
        PROGRESS.update({"version": m["version"], "done": 0, "total": f["size"], "state": "downloading"})
        path = _fetch_file(asset_url(m, f["name"]), updates_dir() / f["name"], f["size"], f["sha256"], session,
                           PROGRESS)
        st = updater.load_state()
        st["download"] = {"version": m["version"], "path": str(path), "sha256": f["sha256"], "size": f["size"],
                          "at": time.time()}
        updater.save_state(st)
        PROGRESS["state"] = "verifying"
        _keep_current_installer(session)
        PROGRESS["state"] = "ready"
        return st["download"]
    except Exception as e:
        PROGRESS.update({"state": "failed", "error": str(e)})
        raise
    finally:
        _lock.release()


def start_download(cfg: dict) -> dict:
    def run():
        try:
            download(cfg)
        except Exception as e:
            log.warning("update download: %s", e)
    if _lock.locked():
        return {"ok": True, "running": True}
    threading.Thread(target=run, name="update-download", daemon=True).start()
    return {"ok": True}


def ready(cfg: dict | None = None) -> dict | None:
    """The downloaded installer, if it is for the version on offer and still on disk."""
    st = updater.load_state()
    d = st.get("download") or {}
    m = st.get("manifest") or {}
    if not d or d.get("version") != m.get("version") or not Path(d.get("path", "")).exists():
        return None
    if cfg is not None and not updater.view(cfg).get("available"):
        return None
    return d


def set_install_on_quit(on: bool) -> dict:
    st = updater.load_state()
    st["install_on_quit"] = bool(on)
    updater.save_state(st)
    return {"ok": True, "install_on_quit": bool(on)}


def view_extra(cfg: dict) -> dict:
    st = updater.load_state()
    p = load_pending() or {}
    return {"can_install": supported(), "install_note": mac_note() or linux_note(), "downloaded": bool(ready(cfg)),
            "progress": dict(PROGRESS),
            "install_on_quit": bool(st.get("install_on_quit")) and bool(ready(cfg)),
            "updated": st.get("updated") or {}, "failed": st.get("failed") or {},
            "installing": p.get("to") if p.get("status") == "installing" else "",
            "renamed": legacy.notice()}


# ---------------- install ----------------

def _schema_version() -> int | None:
    from . import sqldb
    from .config import DATA
    db = db_file(DATA)
    if not db.exists():
        return None
    try:
        conn = sqldb.connect(db, timeout=30)
        try:
            return int(conn.execute("PRAGMA user_version").fetchone()[0])
        finally:
            conn.close()
    except Exception:
        return None


def installer_cmd(path: str, log_name: str) -> list[str]:
    return [path, "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CLOSEAPPLICATIONS", "/RELAUNCH=1",
            f"/LOG={updates_dir() / log_name}"]


def prepare(cfg: dict) -> list[str]:
    """Everything before quitting: checks, a fresh verified backup, pending.json. Returns the installer command."""
    from . import backup, shutdown
    if not supported():
        raise InstallError("installing from the app works on Windows for now")
    d = ready(cfg)
    if not d:
        raise InstallError("download the update first")
    if sha256(Path(d["path"])) != d["sha256"]:
        Path(d["path"]).unlink(missing_ok=True)
        raise InstallError("the downloaded installer changed on disk; download it again")
    if shutdown.sends_in_progress():
        raise InstallError("an email is being sent; try again in a moment")
    from .config import DATA
    if (DATA / "restore.pending").exists():
        raise InstallError("a backup restore is waiting for the next start; restart the app first")
    linux = updater.install_kind() == "appimage"
    mac = mac_stage(Path(d["path"]), d["version"]) if not is_windows() and not linux else None
    lin = linux_stage(Path(d["path"]), d["version"], d["sha256"]) if linux else None
    b = backup.daily(force=True)
    if (b.get("health") or {}).get("ok") is False:
        _remove((mac or lin or {}).get("staged"))
        raise InstallError("the database check failed, so the update was not installed: see Backups")
    st = updater.load_state()
    p = {"status": "installing", "from": updater.current(), "to": d["version"], "installer": d["path"],
         "backup": b.get("backup") or "", "schema": _schema_version(), "starts": 0, "at": time.time()}
    if mac:
        p.update(platform="mac", rollback=mac["previous"], **mac)
        cmd = mac_swap_cmd(mac["app"], mac["staged"], mac["previous"])
    elif lin:
        p.update(platform="linux", rollback=lin["previous"], **lin)
        cmd = linux_swap_cmd(lin["app"], lin["staged"], lin["previous"])
    else:
        rb = st.get("rollback_installer") or {}
        if rb.get("version") != updater.current() or not Path(rb.get("path", "")).exists():
            rb = {}
        p.update(platform="windows", rollback=rb.get("path") or "", rollback_sha256=rb.get("sha256") or "")
        cmd = installer_cmd(d["path"], f"install-{d['version']}.log")
    _save_pending(p)
    st["install_on_quit"] = False
    updater.save_state(st)
    log.info("update %s -> %s: backup %s, rollback %s", updater.current(), d["version"], b.get("backup"),
             "kept" if p["rollback"] else "not available")
    return cmd


def spawn(cmd: list[str]) -> None:
    """Start the installer (Windows) or the swap script (macOS, Linux) so it outlives this process."""
    if is_windows():
        flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        subprocess.Popen(cmd, creationflags=flags, close_fds=True, cwd=str(updates_dir()))
    else:
        from .hostenv import clean_env  # Linux: the new AppImage must not inherit this copy's bundle variables
        subprocess.Popen(cmd, start_new_session=True, close_fds=True, cwd=str(updates_dir()), env=clean_env(),
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


# ---------------- after a start: health check, rollback ----------------

def _say(cfg: dict, title: str, body: str) -> None:
    try:
        from . import notify
        notify.send(cfg, title, body, path="/connections#updates", event="update_available")
    except Exception as e:
        log.info("update notice: %s", e)


def startup(cfg: dict, session=None) -> str:
    """Call first thing at start. Returns "exit" when this start hands over to a rollback, else "".

    pending.status: installing -> the new version counts its starts; rolled_back -> the old version is back."""
    from .i18n import t
    p = load_pending()
    if not p:
        return ""
    cur = str(updater.parse(updater.current()))
    st = updater.load_state()
    if p.get("status") == "rolled_back" and cur == p.get("from"):
        st["failed"] = {"version": p.get("to"), "at": time.time(), "rolled_back": True}
        updater.save_state(st)
        _save_pending(None)
        _say(cfg, t("Update to {version} was undone", version=p.get("to")),
             t("The new version did not start properly, so the version you had is back."))
        return ""
    if p.get("status") == "installing" and cur == p.get("from"):
        if time.time() - float(p.get("at") or 0) < STALE_PENDING:
            return ""  # the installer may still be running
        st["failed"] = {"version": p.get("to"), "at": time.time(), "rolled_back": False}
        updater.save_state(st)
        _remove(p.get("staged"))
        _save_pending(None)
        _say(cfg, t("Update to {version} did not install", version=p.get("to")),
             t("Nothing changed. See Configuration > Updates."))
        return ""
    if p.get("status") != "installing" or cur != p.get("to"):
        return ""
    p["starts"] = int(p.get("starts") or 0) + 1
    if p["starts"] <= MAX_STARTS:
        _save_pending(p)
        return ""
    return "exit" if rollback(cfg, p, session) else ""


def clean_exit() -> None:
    """The new version is quitting normally (Quit, a restart for a setting) before HEALTHY_AFTER: this start did not
    fail, so it no longer counts toward a rollback. Only starts that crash or are killed do."""
    p = load_pending()
    if not p or p.get("status") != "installing" or str(updater.parse(updater.current())) != p.get("to"):
        return
    if int(p.get("starts") or 0) > 0:
        p["starts"] = int(p["starts"]) - 1
        _save_pending(p)


def _rollback_target(p: dict, session=None) -> str:
    """What a rollback may run, checked: pending.json sits in the data folder, so its paths and hashes are never
    trusted on their own. Windows: an installer in data/updates whose hash matches the old version's signed manifest
    (fetched now). macOS: the previous app next to the installed one, that version and with a valid signature.
    Linux: the previous AppImage next to the running one, whose size and hash match the old version's signed manifest.
    "" when it can't be checked (offline, no manifest): then the user reinstalls by hand."""
    try:
        if p.get("platform") == "linux":
            app = linux_app()
            if app is None:
                return ""
            prev = app.parent / f".{app.name}.previous"
            if prev.is_symlink() or not prev.is_file() or not is_appimage(prev):
                return ""
            f = _signed_manifest(str(p.get("from")), session)["files"].get(updater.platform_key() or "") or {}
            if f.get("size") != prev.stat().st_size or f.get("sha256") != sha256(prev):
                return ""
            return str(prev)
        if p.get("platform") == "mac":
            app = mac_app()
            prev = app.parent / f".{app.name}.previous"
            if prev.is_symlink() or not prev.is_dir():
                return ""
            info = plistlib.loads((prev / "Contents" / "Info.plist").read_bytes())
            if str(updater.parse(info.get("CFBundleShortVersionString"))) != p.get("from"):
                return ""
            _run(["codesign", "--verify", "--deep", "--strict", str(prev)])
            return str(prev)
        if not p.get("rollback"):
            return ""
        path = Path(p["rollback"]).resolve(strict=True)
        if path.parent != updates_dir().resolve() or not path.is_file():
            return ""
        f = _signed_manifest(str(p.get("from")), session)["files"].get(updater.platform_key() or "") or {}
        if f.get("name") != path.name or f.get("size") != path.stat().st_size or f.get("sha256") != sha256(path):
            return ""
        return str(path)
    except Exception as e:
        log.warning("rollback not verified: %s", e)
        return ""


def rollback(cfg: dict, p: dict, session=None) -> bool:
    """Put the old version back. False when there is nothing to roll back with (the app keeps running)."""
    from . import backup
    from .i18n import t
    st = updater.load_state()
    st["skipped"] = p.get("to")
    mac = p.get("platform") == "mac"
    path = _rollback_target(p, session)
    if not path:
        st["failed"] = {"version": p.get("to"), "at": time.time(), "rolled_back": False, "manual": True}
        updater.save_state(st)
        _save_pending(None)
        _say(cfg, t("Lock & Land {version} is not starting properly", version=p.get("to")),
             t("Reinstall the version you had from the releases page. Your data is kept."))
        return False
    schema = _schema_version()
    if p.get("backup") and p.get("schema") is not None and schema is not None and schema != p["schema"]:
        try:
            backup.request_restore(p["backup"])  # runs on the old version's first start, before the database opens
        except Exception as e:
            log.error("rollback restore: %s", e)
            _say(cfg, t("Restore your database after the undo"),
                 t("The backup made before the update ({name}) could not be restored: {error}. If the app misbehaves, restore the newest backup from before the update in Configuration > Backups.",  # noqa: E501
                   name=p["backup"], error=e))
    updater.save_state(st)
    p["status"] = "rolled_back"
    _save_pending(p)
    log.warning("update to %s failed %s times: rolling back to %s", p.get("to"), p.get("starts"), p.get("from"))
    if mac:
        app = mac_app()
        spawn(mac_swap_cmd(str(app), path, str(app.parent / f".{app.name}.failed")))
    elif p.get("platform") == "linux":
        app = linux_app()
        spawn(linux_swap_cmd(str(app), path, str(app.parent / f".{app.name}.failed")))
    else:
        spawn(installer_cmd(path, f"rollback-{p.get('from')}.log"))
    return True


def mark_healthy(cfg: dict) -> bool:
    """The new version stayed up: the update is done. Keep its installer for the next rollback, drop the rest."""
    from .i18n import t
    p = load_pending()
    cur = str(updater.parse(updater.current()))
    if not p or p.get("status") != "installing" or cur != p.get("to"):
        return False
    st = updater.load_state()
    st["updated"] = {"from": p.get("from"), "to": cur, "at": time.time()}
    st.pop("download", None)
    st.pop("failed", None)
    inst = Path(p.get("installer") or "")
    keep = {"pending.json"}
    if p.get("platform") in ("mac", "linux"):
        app = Path(p.get("app") or "")
        for leftover in (p.get("previous"), str(app.parent / f".{app.name}.failed")):
            _remove(leftover)
    elif inst.exists():
        st["rollback_installer"] = {"version": cur, "path": str(inst), "sha256": sha256(inst)}
        keep.add(inst.name)
    updater.save_state(st)
    for f in updates_dir().iterdir():
        if f.is_file() and f.name not in keep and not f.name.endswith(".log"):
            f.unlink(missing_ok=True)
    _save_pending(None)
    _say(cfg, t("Lock & Land was updated to {version}", version=cur),
         t("Open Configuration > Updates to see what is new."))
    return True
