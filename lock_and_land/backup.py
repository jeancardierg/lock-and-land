"""Daily database health check and rolling backups of lock-and-land.db (encrypted like the database itself).

- daily(): once a day (the main queue checks every hour), PRAGMA quick_check, then an encrypted copy in
  data/backups/lock-and-land-YYYYMMDD-HHMM.db. Kept: the newest copy of each of the last KEEP days that have one, plus up
  to KEEP_TODAY copies from today ("Back up now", update installs), plus the copy an update or a restore still needs. A database that fails the check is never
  copied over a good backup: the result is recorded and shown on the Configuration page instead.
- Restore is staged: request_restore() writes data/restore.pending and the app restarts; at the next start, before
  anything opens the database, run_pending_restore() renames the current file to lock-and-land.db.replaced-<time>
  (the newest one is kept, older ones go with the backup rotation) and puts the backup in its place.
"""
from __future__ import annotations

import io
import json
import logging
import os
import shutil
import threading
import time
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from . import sqldb
from .config import DATA
from .legacy import OLD_DB, backup_prefixes, db_file
from .errors import one_line

log = logging.getLogger(__name__)
KEEP = 7         # days of history
KEEP_TODAY = 10  # copies from today ("Back up now" pressed again and again can't push the older days out)
EVERY_H = 24


def _dir() -> Path:
    return DATA / "backups"


def _health_file() -> Path:
    return DATA / "db_health.json"


def health() -> dict:
    try:
        return json.loads(_health_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"ok": None, "detail": "not checked yet"}


def _write_health(ok: bool, detail: str, backup: str | None = None) -> dict:
    h = {"ok": ok, "detail": detail, "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    if backup:
        h["backup"] = backup
    elif health().get("backup"):
        h["backup"] = health()["backup"]
    _health_file().write_text(json.dumps(h), encoding="utf-8")
    return h


def backups() -> list[dict]:
    d = _dir()
    if not d.exists():
        return []
    out = []
    found = {p for pre in backup_prefixes() for p in d.glob(pre + "*.db")}  # older ones keep their old names
    for p in sorted(found, key=lambda p: _stamp(p.name), reverse=True):
        out.append({"name": p.name, "bytes": p.stat().st_size,
                    "date": datetime.fromtimestamp(p.stat().st_mtime).strftime("%Y-%m-%d %H:%M")})
    return out


def due(now: float | None = None) -> bool:
    b = backups()
    if not b:
        return True
    newest = (_dir() / b[0]["name"]).stat().st_mtime
    return (now or time.time()) - newest >= EVERY_H * 3600 - 300


_writing: set[Path] = set()   # .part files backups in this app are writing now
_writing_lock = threading.Lock()


def daily(force: bool = False, path: Path | None = None) -> dict:
    path = Path(path or db_file(DATA))
    if not path.exists():
        return {"skipped": "no database yet"}
    if not force and not due():
        return {"skipped": "backed up within the last day"}
    try:
        conn = sqldb.connect(path, timeout=30)
        res = [r[0] for r in conn.execute("PRAGMA quick_check").fetchall()]
    except Exception as e:
        log.warning("backup: could not open the database: %s", e)
        return {"health": _write_health(False, f"could not open the database ({type(e).__name__})")}
    if res != ["ok"]:
        conn.close()
        log.error("database check failed: %s", res[:5])
        return {"health": _write_health(False, "; ".join(res[:5]))}
    _dir().mkdir(parents=True, exist_ok=True)
    dst = _dir() / f"lock-and-land-{datetime.now().strftime('%Y%m%d-%H%M')}.db"
    # not listed as a backup until it is complete; its own name, so two backups at once (Back up now pressed twice,
    # the install-time backup and the hourly one) never write or delete each other's file
    part = dst.with_name(f"{dst.name}.{os.getpid()}-{threading.get_ident()}.part")
    with _writing_lock:
        for stale in _dir().glob("*.part"):  # left by a backup that was cut off (app force-closed, PC switched off)
            if stale not in _writing:
                stale.unlink(missing_ok=True)
        _writing.add(part)
    try:
        try:
            sqldb.copy(conn, part)
        finally:
            conn.close()
        os.replace(part, dst)
    finally:
        with _writing_lock:
            _writing.discard(part)
        part.unlink(missing_ok=True)   # only there if the copy failed
    for old in to_rotate([b["name"] for b in backups()], _needed()):
        (_dir() / old).unlink(missing_ok=True)
    _prune_replaced()
    log.info("database ok, backed up to %s", dst.name)
    return {"health": _write_health(True, "ok", dst.name), "backup": dst.name}


def _prune_replaced() -> None:
    """Keep only the newest lock-and-land.db.replaced-<time> (with its -wal/-shm) that restores leave behind."""
    def stamp(f: Path) -> str:
        return f.name.split(".replaced-")[1][:15]  # YYYYMMDD-HHMMSS

    files = list(DATA.glob("lock-and-land.db.replaced-*")) + list(DATA.glob(OLD_DB + ".replaced-*"))
    newest = max(map(stamp, files), default="")
    for f in files:
        if stamp(f) != newest:
            try:
                f.unlink()
            except OSError as e:
                log.info("could not delete %s: %s", f.name, e)


def _stamp(name: str) -> str:
    """YYYYMMDD[-HHMM].db, whichever name prefix the backup has (lock-and-land-, or the one from before the rename)."""
    for pre in backup_prefixes():
        if name.startswith(pre):
            return name[len(pre):]
    return name


def _day(name: str) -> str:
    return _stamp(name)[:8]   # lock-and-land-YYYYMMDD[-HHMM].db


def to_rotate(names: list[str], needed: set[str] = frozenset(), today: str | None = None) -> list[str]:
    """Which backups to delete, newest first in `names`: everything except up to KEEP_TODAY from today, the newest
    of each of the last KEEP days that have a backup (today counts as one), and the ones still `needed`."""
    today = today or datetime.now().strftime("%Y%m%d")
    keep, days, today_n = set(needed), [], 0
    for n in sorted(names, key=_stamp, reverse=True):
        d = _day(n)
        if d == today and today_n < KEEP_TODAY:
            keep.add(n)
            today_n += 1
        if d not in days:
            days.append(d)
            if len(days) <= KEEP:
                keep.add(n)
    return [n for n in sorted(names, key=_stamp, reverse=True) if n not in keep]


def _needed() -> set[str]:
    """Backups something still relies on: the pre-update copy a rollback would restore, a staged restore."""
    out = set()
    try:
        from .updater_install import load_pending
        p = load_pending() or {}
        if p.get("backup") and p.get("status") in ("installing", "rolled_back"):
            out.add(p["backup"])
    except Exception as e:  # never stop a backup over this
        log.info("backup rotation: could not read the pending update: %s", e)
    try:
        out.add(_pending().read_text(encoding="utf-8").strip())
    except OSError:
        pass
    return out


def _pending() -> Path:
    return DATA / "restore.pending"


def request_restore(name: str) -> dict:
    # Use the listed file name, never the caller's string, so no path from outside reaches the file system.
    name = next((b["name"] for b in backups() if b["name"] == name), None)
    if name is None:
        raise ValueError("No such backup")
    src = _dir() / name
    conn = None
    try:  # must open with this computer's key, or restoring it would lock you out
        conn = sqldb.connect(src)
        ok = conn.execute("PRAGMA quick_check").fetchone()[0] == "ok"
    except Exception as e:  # not a database, damaged, or locked with another key
        log.warning("restore: %s can't be read: %s", one_line(name), one_line(e))
        ok = False
    finally:
        if conn is not None:
            conn.close()
    if not ok:
        raise ValueError(f"{name} fails the database check; pick another backup")
    _pending().write_text(name, encoding="utf-8")
    return {"staged": name}


def run_pending_restore() -> dict | None:
    """At start, before the database is opened: swap in the staged backup. The current file is kept.
    If the swap fails (on Windows a file still in use can't be renamed), everything is put back and the restore
    stays pending for the next start: it is never silently forgotten."""
    p = _pending()
    if not p.exists():
        return None
    name = p.read_text(encoding="utf-8").strip()
    src = _dir() / name
    dst = db_file(DATA)
    if not src.exists():
        p.unlink(missing_ok=True)
        log.error("restore: %s is gone", name)
        return {"error": f"{name} not found"}
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    moved: list[tuple[Path, Path]] = []
    try:
        for side in ("", "-wal", "-shm"):
            f = dst.with_name(dst.name + side)
            if f.exists():
                kept = f.with_name(f"{dst.name}.replaced-{stamp}{side}")
                os.replace(f, kept)
                moved.append((kept, f))
        shutil.copy2(src, dst)
    except OSError:
        if not any(f == dst for _, f in moved):  # no database before: drop a half-made copy
            try:
                dst.unlink(missing_ok=True)
            except OSError:
                pass
        for kept, f in reversed(moved):  # put the current files back (over a half-made copy)
            try:
                os.replace(kept, f)
            except OSError as e:
                log.error("restore: could not put %s back (%s)", f.name, e)
        raise
    p.unlink(missing_ok=True)
    log.warning("restored the database from %s (previous file kept as lock-and-land.db.replaced-%s)", name, stamp)
    from . import audit
    audit.event("database restored from a backup", name)
    _write_health(True, f"restored from {name}", name)
    return {"restored": name, "kept": f"lock-and-land.db.replaced-{stamp}"}


# ---------------- export: one encrypted file to keep somewhere else (another drive, a USB stick) ----------------
#
# The export is a zip (an encrypted database backup, facts/, cv/ and config.yaml) sealed with AES-256-GCM under a key
# derived from the database key, so a lost USB stick shows nothing: on a new computer restore the recovery key first,
# then Import exported backup. File layout: MAGIC, 16-byte salt, 12-byte nonce, ciphertext + tag.

_NOT_EXPORTED = {".env", "token.json", "credentials.json"}   # old plain-text secret files (secrets.import_legacy)
EXPORT_SUFFIX = ".llbackup"
MAGIC = b"LLBAK1\n"
_INFO = b"lock-and-land backup export v1"
MAX_IMPORT_BYTES = 2 * 1024 ** 3
_IMPORTABLE = ("data/backups/", "facts/", "cv/")


def _exportable(p: Path) -> bool:
    return (p.is_file() and p.name.lower() not in _NOT_EXPORTED and not p.name.startswith((".", "~$"))
            and p.suffix not in (".part", ".tmp"))


def _box_key(salt: bytes) -> bytes:
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=salt, info=_INFO).derive(bytes.fromhex(sqldb.db_key(
        create=False)))


def seal(data: bytes) -> bytes:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    salt, nonce = os.urandom(16), os.urandom(12)
    return MAGIC + salt + nonce + AESGCM(_box_key(salt)).encrypt(nonce, data, MAGIC)


def unseal(blob: bytes) -> bytes:
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    if not blob.startswith(MAGIC) or len(blob) < len(MAGIC) + 28 + 16:
        raise ValueError("This is not a Lock & Land backup export")
    salt, nonce = blob[len(MAGIC):len(MAGIC) + 16], blob[len(MAGIC) + 16:len(MAGIC) + 28]
    try:
        return AESGCM(_box_key(salt)).decrypt(nonce, blob[len(MAGIC) + 28:], MAGIC)
    except InvalidTag:
        raise ValueError("This backup was made with another database key: restore its recovery key first") from None


def export(folder: str | Path) -> dict:
    """Write LockAndLand-backup-YYYY-MM-DD.llbackup into `folder`: one encrypted file holding a fresh encrypted
    database backup, facts/, cv/ and config.yaml. No logs, caches, updates or secrets (those stay in the keychain).
    It opens only with this database key: on a new computer restore the recovery key, then import it."""
    home = DATA.parent
    folder = Path(folder).expanduser()
    if not folder.is_absolute() or not folder.is_dir():
        raise ValueError("Pick an existing folder")
    if folder.resolve().is_relative_to(home.resolve()):
        raise ValueError("Pick a folder outside the Lock & Land data folder (another drive or a USB stick is best)")
    try:
        sqldb.db_key(create=False)
    except RuntimeError:
        raise ValueError("Nothing to export yet: the database key is made the first time Lock & Land saves a job") \
            from None
    fresh = daily(force=True)
    db = fresh.get("backup") or next((b["name"] for b in backups()), None)  # a failed check: the newest good copy
    files: list[tuple[Path, str]] = []
    if db:
        files.append((_dir() / db, f"data/backups/{db}"))
    if (home / "config.yaml").is_file():
        files.append((home / "config.yaml", "config.yaml"))
    for sub in ("facts", "cv"):
        for p in sorted((home / sub).rglob("*")):
            if _exportable(p):
                files.append((p, p.relative_to(home).as_posix()))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for src, arc in files:
            z.write(src, arc)
    dst = folder / f"LockAndLand-backup-{datetime.now().strftime('%Y-%m-%d')}{EXPORT_SUFFIX}"
    part = dst.with_name(dst.name + ".part")
    try:
        part.write_bytes(seal(buf.getvalue()))
        os.replace(part, dst)
    finally:
        part.unlink(missing_ok=True)
    log.info("exported %d files to %s", len(files), dst.name)
    from . import audit
    audit.event("backup exported", dst.name)
    return {"path": str(dst), "files": len(files), "database": db}


def import_export(path: str | Path) -> dict:
    """Unpack an exported backup into this data folder: the database backup joins Daily check and backups (pick it
    there to restore), facts/, cv/ and config.yaml are put in place; a file that would be replaced is kept next to it
    as <name>.before-import-<time>. Takes .llbackup files (needs the same database key) and older plain .zip ones."""
    home = DATA.parent
    path = Path(path).expanduser()
    if not path.is_file():
        raise ValueError("Pick an exported backup file")
    if path.stat().st_size > MAX_IMPORT_BYTES:
        raise ValueError("That file is too big to be a Lock & Land backup")
    raw = path.read_bytes()
    data = raw if raw[:4] == b"PK\x03\x04" else unseal(raw)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    put, kept, db = [], [], None
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for info in z.infolist():
            name = info.filename.replace("\\", "/")
            parts = name.split("/")
            if info.is_dir() or name.startswith("/") or ".." in parts or ":" in name:
                continue
            if name != "config.yaml" and not name.startswith(_IMPORTABLE):
                continue
            if name.startswith("data/backups/") and (len(parts) != 3 or not parts[2].endswith(".db")):
                continue
            dst = home / name
            dst.parent.mkdir(parents=True, exist_ok=True)
            if dst.exists():
                aside = dst.with_name(f"{dst.name}.before-import-{stamp}")
                os.replace(dst, aside)
                kept.append(aside.relative_to(home).as_posix())
            with z.open(info) as src, open(dst, "wb") as out:
                shutil.copyfileobj(src, out)
            put.append(name)
            if name.startswith("data/backups/"):
                db = parts[2]
    from . import audit
    audit.event("backup imported", path.name)
    return {"files": len(put), "database": db, "kept_aside": kept}
