"""The app's old internal name, and the one-time move of an install that still uses it.

Before 0.7.1 the package, program, folders, keychain service, start-at-login entry, database file and queues were
all named after the old internal name. This module is the ONLY place that still knows it (a test fails the build if
it shows up anywhere else). Delete this module, its calls and tests/test_rename_lock_and_land.py in 0.7.3, two
releases after the move shipped.

How an install moves (Jean's plan, 17 Dec 2026):
- The installer (packaging/lock-and-land.iss) puts the new program in Programs\\lock-and-land, removes the old one
  and points the new home.txt at the data folder you already had. Until the move below has run, the app keeps
  working on the old folder, the old database file name and the old keychain entries.
- early() (every start, cheap): environment variables, the start-at-login entry and the Claude Desktop entry, which
  name the program's path. Nothing in the data folder changes here.
- move_folder() (before the data folder is fixed for the process): once an update has passed its health check
  (rollback window closed): rename the default data folder, the files in it and the pointer file. A folder you
  picked yourself is never renamed. Each step can be repeated, so a crash halfway simply continues next start.
- move_keychain() (once the folder has moved): copy every keychain entry to the new service, read each copy back,
  check the database opens with the copied key, and only then delete the old entries.

Only the standard library at module level: move_folder() runs before lock_and_land.config fixes HOME.
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import sys
from datetime import datetime
from pathlib import Path

log = logging.getLogger(__name__)

NEW = "lock-and-land"
OLD = "jobhunter"                       # the old internal name
OLD_DB = OLD + ".db"                    # data/<old>.db (+ -wal, -shm, .replaced-<time>)
OLD_LOG = OLD + ".log"
OLD_BACKUP_PREFIX = OLD + "-"           # data/backups/<old>-YYYYMMDD-HHMM.db
OLD_ENV = "JOBHUNTER_"                  # old environment variable prefix
OLD_SERVICE = OLD                       # keychain service
OLD_RUN_VALUE = OLD                     # HKCU ...\Run value name (Windows)
OLD_LAUNCH_LABEL = f"app.{OLD}.tray"    # LaunchAgent (macOS)
OLD_XDG_NAME = f"{OLD}.desktop"         # ~/.config/autostart (Linux)
OLD_QUEUES = {f"{OLD}-main": f"{NEW}-main", f"{OLD}-gpu": f"{NEW}-gpu"}
OLD_PREFS_PREFIX, NEW_PREFS_PREFIX = "jh_", "ll_"   # window/prefs.json and the pages' localStorage keys
OLD_SOURCE_FOLDERS = [f"*/{OLD}-v3", f"*/{OLD}", f"{OLD}-v3", OLD, f"*/*/{OLD}-v3"]  # very old source installs
STATE = "renamed.json"                  # in the new app config folder: what moved, and when


# ---------------- old places ----------------

def old_cfg_dir() -> Path:
    if sys.platform == "win32":
        return Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming") / OLD
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / OLD
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / OLD


def old_default_home() -> Path:
    if sys.platform == "win32":
        return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / OLD
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / OLD
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / OLD


def new_cfg_dir() -> Path:  # same as config.app_config_dir() (stdlib only here)
    return old_cfg_dir().with_name(NEW)


def new_default_home() -> Path:  # same as config.default_home()
    return old_default_home().with_name(NEW)


def has_data(p: Path) -> bool:
    p = Path(p)
    return (p / "config.yaml").is_file() or (p / "data" / f"{NEW}.db").is_file() or (p / "data" / OLD_DB).is_file()


def old_home() -> Path | None:
    """The data folder an install from before the rename uses: the old home.txt, else the old default folder."""
    try:
        txt = (old_cfg_dir() / "home.txt").read_text(encoding="utf-8").strip()
        if txt and has_data(Path(txt).expanduser()):
            return Path(txt).expanduser()
    except OSError:
        pass
    d = old_default_home()
    return d if has_data(d) else None


def db_file(data: Path) -> Path:
    """data/lock-and-land.db, or the old file name while the move hasn't run yet."""
    new = Path(data) / f"{NEW}.db"
    old = Path(data) / OLD_DB
    return old if (not new.exists() and old.exists()) else new


def backup_prefixes() -> tuple[str, ...]:
    return (f"{NEW}-", OLD_BACKUP_PREFIX)


# ---------------- every start ----------------

def import_env() -> None:
    """Old environment variables (scripts, a Claude Desktop entry written before the rename) still work."""
    for k, v in list(os.environ.items()):
        if k.startswith(OLD_ENV):
            os.environ.setdefault("LOCK_AND_LAND_" + k[len(OLD_ENV):], v)


def _win_run_value(delete: bool = False) -> bool:
    import winreg
    path = r"Software\Microsoft\Windows\CurrentVersion\Run"
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path, 0,
                            winreg.KEY_QUERY_VALUE | (winreg.KEY_SET_VALUE if delete else 0)) as k:
            winreg.QueryValueEx(k, OLD_RUN_VALUE)
            if delete:
                winreg.DeleteValue(k, OLD_RUN_VALUE)
            return True
    except OSError:
        return False


def old_autostart_paths() -> list[Path]:
    if sys.platform == "darwin":
        return [Path.home() / "Library" / "LaunchAgents" / f"{OLD_LAUNCH_LABEL}.plist"]
    if sys.platform != "win32":
        return [Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "autostart" / OLD_XDG_NAME]
    return []


def fix_autostart() -> bool:
    """An old start-at-login entry (it starts a program that is gone) becomes the new one. True if one was found."""
    found = False
    if sys.platform == "win32":
        found = _win_run_value(delete=True)
    else:
        for p in old_autostart_paths():
            if p.exists():
                found = True
                if sys.platform == "darwin":
                    import subprocess
                    subprocess.run(["launchctl", "unload", str(p)], capture_output=True, timeout=20)
                p.unlink(missing_ok=True)
    if found:
        from .desktop import autostart
        autostart.enable()
        log.info("start at login: old entry replaced")
    return found


def fix_claude_entry() -> bool:
    """A Claude Desktop entry written before the rename names the old program folder and the old variable: rewrite
    it (only if you had turned the AI assistant link on). True if it changed."""
    from . import assistant_clients as ac
    changed = False
    for f in ac.config_paths():
        try:
            data = ac._read(f)
        except ac.ConfigProblem:
            continue
        servers = dict(data.get("mcpServers") or {})
        e = servers.get(ac.ENTRY)
        if not e or OLD not in json.dumps(e) or e == ac.server_entry():
            continue
        servers[ac.ENTRY] = ac.server_entry()
        data["mcpServers"] = servers
        ac._write(f, data)
        changed = True
        log.info("Claude Desktop entry updated after the rename: %s", f)
    return changed


def early() -> dict:
    out = {}
    for name, fn in (("autostart", fix_autostart), ("claude", fix_claude_entry)):
        try:
            out[name] = fn()
        except Exception as e:  # never block a start on this
            log.warning("rename %s: %s", name, e)
            out[name] = f"error: {e}"
    return out


def fix_queue_names(conn) -> int:
    """Huey keeps the queue name next to each waiting task: carry waiting tasks over to the renamed queues."""
    n = 0
    for table in ("task", "schedule", "kv", "counter"):
        for old, new in OLD_QUEUES.items():
            try:
                n += conn.execute(f"UPDATE OR IGNORE {table} SET queue=? WHERE queue=?", (new, old)).rowcount  # noqa: S608
                conn.execute(f"DELETE FROM {table} WHERE queue=?", (old,))  # noqa: S608 - a key already there anew
            except Exception as e:  # table not there yet (a new queue file)
                if "no such table" not in str(e):
                    raise
    conn.commit()
    return n


def fix_prefs(prefs: dict, drop: bool = True) -> bool:
    """window/prefs.json (it also holds the pages' localStorage: saved filters, the job you were on, theme,
    colours, language): jh_theme, jh_filters, ... become ll_theme, ll_filters, ... A value already saved under the
    new key wins. drop=False keeps the old keys too (before the move, so a rollback still finds them)."""
    changed = False
    for k in [k for k in prefs if k.startswith(OLD_PREFS_PREFIX)]:
        new = NEW_PREFS_PREFIX + k[len(OLD_PREFS_PREFIX):]
        if new not in prefs:
            prefs[new] = prefs[k]
            changed = True
        if drop:
            del prefs[k]
            changed = True
    return changed


# ---------------- the one-time move ----------------

def load_state() -> dict:
    try:
        d = json.loads((new_cfg_dir() / STATE).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_state(st: dict) -> None:
    new_cfg_dir().mkdir(parents=True, exist_ok=True)
    tmp = new_cfg_dir() / (STATE + ".tmp")
    tmp.write_text(json.dumps(st, indent=1), encoding="utf-8")
    os.replace(tmp, new_cfg_dir() / STATE)


def update_settling(home: Path) -> bool:
    """True while an in-app update is still in its health check: a rollback must find everything where it was."""
    try:
        p = json.loads((Path(home) / "data" / "updates" / "pending.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(p, dict) and p.get("status") == "installing"


def _rename_data_files(data: Path) -> list[str]:
    """<old>.db(-wal, -shm, .replaced-*) -> lock-and-land.db..., <old>.log* -> lock-and-land-old.log*,
    backups/<old>-*.db -> backups/lock-and-land-*.db. Never overwrites a file that already exists."""
    done = []
    pairs = []
    for p in data.glob(OLD + ".*"):
        if p.name.startswith(OLD_DB):
            pairs.append((p, data / (f"{NEW}.db" + p.name[len(OLD_DB):])))
        elif p.name.startswith(OLD_LOG):
            pairs.append((p, data / (f"{NEW}-old.log" + p.name[len(OLD_LOG):])))
    b = data / "backups"
    if b.is_dir():
        pairs += [(p, b / (f"{NEW}-" + p.name[len(OLD_BACKUP_PREFIX):])) for p in b.glob(OLD_BACKUP_PREFIX + "*")]
    # the database and its -wal/-shm move together, or not at all
    db = [x for x in pairs if x[0].name in (OLD_DB, OLD_DB + "-wal", OLD_DB + "-shm")]
    if db and any(dst.exists() for _, dst in db):
        raise RuntimeError(f"both {OLD_DB} and {NEW}.db are in {data}: left as they are")
    for src, dst in pairs:
        if dst.exists():
            continue
        os.replace(src, dst)
        done.append(dst.name)
    return done


def _same_files(a: Path, b: Path) -> list[str]:
    want = {str(p.relative_to(a)): p.stat().st_size for p in a.rglob("*") if p.is_file() and not p.name.endswith(".lock")}
    got = {str(p.relative_to(b)): p.stat().st_size for p in b.rglob("*") if p.is_file()}
    return [k for k, v in want.items() if got.get(k) != v]


def _is_legacy(src: Path | None) -> bool:
    if old_cfg_dir().is_dir():
        return True
    if src is None:
        return False
    data = Path(src) / "data"
    return (_norm(src) == _norm(old_default_home()) or (data / OLD_DB).exists() or any(data.glob(OLD_LOG + "*"))
            or ((data / "backups").is_dir() and any((data / "backups").glob(OLD_BACKUP_PREFIX + "*"))))


def move_folder(home: Path | None = None) -> dict | None:
    """The data-folder part of the move. Call at start, before HOME is fixed and while no other instance runs.
    home: the data folder this start would use. Returns what happened, or None when there's nothing to do."""
    if os.environ.get("LOCK_AND_LAND_HOME"):
        return None  # a folder given by hand (tests, scripts): never moved
    st = load_state()
    if st.get("folder") == "done":
        return None
    src = Path(home) if home else old_home()
    if src is not None and not has_data(src):
        src = None
    if not _is_legacy(src):
        return None  # nothing carries the old name (a new install): nothing to do
    if src is not None and update_settling(src):
        return {"waiting": "update health check"}
    res: dict = {"at": datetime.now().isoformat(timespec="seconds")}
    try:
        if src is not None:
            dst = src
            if _norm(src) == _norm(old_default_home()):
                dst = new_default_home()
                if has_data(dst):
                    raise RuntimeError(f"{dst} already holds Lock & Land data: {src} left as it is")
                try:
                    os.replace(src, dst)  # same parent folder, so one rename
                except OSError as e:  # Windows: a file in it is open (Explorer, antivirus, OneDrive)
                    log.info("rename failed (%s): copying instead", e)
                    shutil.copytree(src, dst, dirs_exist_ok=True, ignore=shutil.ignore_patterns("*.lock"))
                    bad = _same_files(src, dst)
                    if bad:
                        raise RuntimeError(f"{len(bad)} file(s) didn't copy correctly, e.g. {bad[0]}") from e
                    kept = src.with_name(f"{NEW}-before-rename.moved-{datetime.now():%Y%m%d-%H%M%S}")
                    try:
                        os.replace(src, kept)
                        res["old_folder_kept_as"] = str(kept)
                    except OSError:
                        res["old_folder_kept_as"] = str(src)
            res["data_folder"] = str(dst)
            res["files"] = _rename_data_files(dst / "data")
            prefs = dst / "data" / "window" / "prefs.json"
            if prefs.is_file():
                try:
                    d = json.loads(prefs.read_text(encoding="utf-8"))
                    if isinstance(d, dict) and fix_prefs(d):
                        prefs.write_text(json.dumps(d), encoding="utf-8")
                except (OSError, ValueError) as e:
                    log.info("prefs: %s", e)
            new_cfg_dir().mkdir(parents=True, exist_ok=True)
            (new_cfg_dir() / "home.txt").write_text(str(dst), encoding="utf-8")
        # the rest of the old app config folder (a data-folder change request, its last result), then the folder
        # itself (on macOS it was the data folder, already renamed above)
        if old_cfg_dir().is_dir():
            new_cfg_dir().mkdir(parents=True, exist_ok=True)
            for p in old_cfg_dir().iterdir():
                if p.name != "home.txt" and p.is_file() and not (new_cfg_dir() / p.name).exists():
                    shutil.copy2(p, new_cfg_dir() / p.name)
            shutil.rmtree(old_cfg_dir())
        st.update(folder="done", folder_result=res)
        res["ok"] = True
    except Exception as e:
        res.update(ok=False, error=f"{type(e).__name__}: {e}")
        st["folder_result"] = res
        log.warning("rename: data folder not moved: %s", res["error"])
    try:
        _save_state(st)
    except OSError as e:
        log.warning("rename: state not saved: %s", e)
    return res


def _norm(p: Path) -> str:
    try:
        p = Path(p).expanduser().resolve()
    except OSError:
        pass
    return os.path.normcase(os.path.normpath(str(p)))


def _raw_entries(kr, service: str, name: str) -> dict[str, str]:
    """name and its chunk entries (name#0, name#1, ...) exactly as stored."""
    head = kr.get_password(service, name)
    if head is None:
        return {}
    out = {name: head}
    if head.startswith("chunks:"):
        for i in range(int(head.split(":", 1)[1])):
            v = kr.get_password(service, f"{name}#{i}")
            if v is not None:
                out[f"{name}#{i}"] = v
    return out


def keychain_pending() -> bool:
    """True until move_keychain() has finished (also on a new install, where there is simply nothing old)."""
    return load_state().get("keychain") != "done"


def _replace_raw(kr, service: str, name: str, entries: dict[str, str]) -> None:
    from keyring.errors import PasswordDeleteError
    for k in _raw_entries(kr, service, name):
        try:
            kr.delete_password(service, k)
        except PasswordDeleteError:
            pass
    for k, v in entries.items():
        kr.set_password(service, k, v)


def mirror_to_old(kr, name: str) -> None:
    """secrets.set() before the move: the old entry gets the new value too, so both always agree."""
    _replace_raw(kr, OLD_SERVICE, name, _raw_entries(kr, NEW, name))


def move_keychain(names: list[str], db_check=None) -> dict | None:
    """Copy each entry from the old keychain service to the new one (the old one is the real one until now, see
    secrets.get), read it back, check the database opens with the copied key (db_check), then delete the old
    entries. Runs only after the data folder has moved. Repeats safely."""
    st = load_state()
    if st.get("folder") != "done" or st.get("keychain") == "done":
        return None
    import keyring
    from keyring.errors import PasswordDeleteError
    res: dict = {"at": datetime.now().isoformat(timespec="seconds"), "copied": 0, "deleted": 0}
    try:
        olds: dict[str, dict[str, str]] = {}
        for n in dict.fromkeys(names):
            e = _raw_entries(keyring, OLD_SERVICE, n)
            if e:
                olds[n] = e
        for n, entries in olds.items():
            if _raw_entries(keyring, NEW, n) != entries:
                _replace_raw(keyring, NEW, n, entries)
            if _raw_entries(keyring, NEW, n) != entries:
                raise RuntimeError(f"the copy of {n} in the keychain doesn't read back the same")
            res["copied"] += 1
        if db_check is not None:
            db_check()  # raises if the database doesn't open with the key now in the new service
        for entries in olds.values():
            for k in entries:
                try:
                    keyring.delete_password(OLD_SERVICE, k)
                    res["deleted"] += 1
                except PasswordDeleteError:
                    pass
        res["ok"] = True
        st.update(keychain="done", keychain_result=res)
    except Exception as e:
        res.update(ok=False, error=f"{type(e).__name__}: {e}")
        st["keychain_result"] = res
        log.warning("rename: keychain entries not moved yet: %s", res["error"])
    _save_state(st)
    return res


def get_old_secret(kr, name: str) -> str | None:
    """Read fallback while the keychain move hasn't happened: the old service, chunks joined."""
    e = _raw_entries(kr, OLD_SERVICE, name)
    head = e.get(name)
    if head and head.startswith("chunks:"):
        return "".join(e.get(f"{name}#{i}", "") for i in range(int(head.split(":", 1)[1])))
    return head


def get_new_secret(kr, name: str) -> str | None:
    e = _raw_entries(kr, NEW, name)
    head = e.get(name)
    if head and head.startswith("chunks:"):
        return "".join(e.get(f"{name}#{i}", "") for i in range(int(head.split(":", 1)[1])))
    return head


def delete_old_secret(kr, name: str) -> None:
    from keyring.errors import PasswordDeleteError
    for k in _raw_entries(kr, OLD_SERVICE, name):
        try:
            kr.delete_password(OLD_SERVICE, k)
        except PasswordDeleteError:
            pass


def notice(days: int = 7) -> str:
    """The new data folder, for one line in Configuration > Updates during the week after the move."""
    st = load_state()
    r = st.get("folder_result") or {}
    if st.get("folder") != "done" or not r.get("ok") or not r.get("data_folder"):
        return ""
    try:
        if (datetime.now() - datetime.fromisoformat(r["at"])).days >= days:
            return ""
    except (KeyError, TypeError, ValueError):
        return ""
    return r["data_folder"]
